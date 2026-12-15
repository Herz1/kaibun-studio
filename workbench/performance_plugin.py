"""SC Performance Link: punctuation speech units, audio-bound captions and direction."""
import re
import copy
import math
from core import CONFIG, PROJECTS, read_json, save_project, safe_id

VERSION='performance-link-4.0'
PUNCT='、，,。！？!?；;：:…'

def speech_units(text):
    # Attach leading punctuation to actual words, never synthesize punctuation alone.
    units=[];prefix=''
    for part in re.findall(r'[^、，,。！？!?；;：:…]+[、，,。！？!?；;：:…]*|[、，,。！？!?；;：:…]+',text):
        if not re.search(r'[\w一-龯ぁ-んァ-ヶ]',part):prefix+=part;continue
        part=prefix+part.strip();prefix=''
        if part:units.append(part)
    if prefix and units:units[-1]+=prefix
    attached=[]
    for unit in units:
        if attached and re.fullmatch(r'[っッ][。！？!?…]+',unit):attached[-1]+=unit
        else:attached.append(unit)
    units=attached
    natural=[];stutter=''
    for unit in units:
        if len(re.sub(r'\W','',unit))<=2 and unit[-1:] in '、，,':stutter+=unit;continue
        natural.append(stutter+unit);stutter=''
    if stutter:
        if natural:natural[-1]+=stutter
        else:natural.append(stutter)
    grouped=[];index=0
    while index<len(natural):
        unit=natural[index];index+=1
        # A lone stutter or two-kanji question has too little phonetic context.
        # Keep punctuation boundaries, combining tiny reactions into one short take.
        while len(re.sub(r'\W','',unit))<4 and index<len(natural) and len(unit+natural[index])<=42 and not re.search('コホン|こほん|ゴホン',unit):
            unit+=natural[index];index+=1
        grouped.append(unit)
    return grouped

def semantic_speech_units(text):
    sentences=[s for s in re.findall(r'.+?(?:[。！？!?]+[」』”’]*|$)',text,re.S) if s.strip()]
    result=[];pending=''
    for sentence in sentences:
        if len(pending+sentence)<=60:
            pending+=sentence
            if len(re.sub(r'\W','',pending))>=10:result.append(pending);pending=''
        else:
            if pending:result.append(pending);pending=''
            if len(sentence)<=60:result.append(sentence)
            else:
                acc=''
                for clause in speech_units(sentence):
                    if acc and len(acc+clause)>55:result.append(acc);acc=''
                    acc+=clause
                if acc:result.append(acc)
    if pending:
        if result and len(result[-1]+pending)<=65:result[-1]+=pending
        else:result.append(pending)
    return result

def caption_pages(text,limit=17):
    from semantic_captions import caption_pages as semantic_pages
    return semantic_pages(text,limit)

def caption_cues(text,segments):
    units=speech_units(text)
    if not segments:return []
    if len(units)==len(segments):
        result=[]
        for unit,segment in zip(units,segments):result.extend(_caption_group(unit,[segment]))
        return result
    n,m=len(segments),len(units);dp={(0,0):(0,None)};ratio=(sum(len(s['text']) for s in segments)+1)/(len(text)+1)
    for i in range(n+1):
        for j in range(m+1):
            if (i,j) not in dp:continue
            for k in range(1,min(3,n-i)+1):
                for l in range(1,min(3,m-j)+1):
                    a=''.join(s['text'] for s in segments[i:i+k]);b=''.join(units[j:j+l]);terminal=lambda s:bool(re.search(r'[。！？!?][」』]*$',s))
                    cost=abs(math.log(((len(a)+2)/(len(b)+2))/ratio))+.3*(k+l-2)+(.7 if terminal(a)!=terminal(b) else 0)
                    value=dp[(i,j)][0]+cost
                    if (i+k,j+l) not in dp or value<dp[(i+k,j+l)][0]:dp[(i+k,j+l)]=(value,(i,j,k,l))
    if (n,m) not in dp:return _caption_group(text,segments)
    groups=[];at=(n,m)
    while at!=(0,0):
        _,prev=dp[at];i,j,k,l=prev;groups.append((''.join(units[j:j+l]),segments[i:i+k]));at=(i,j)
    return [cue for unit,group in reversed(groups) for cue in _caption_group(unit,group)]

def _caption_group(text,segments):
    pages=caption_pages(text);weight=sum(max(1,len(p)) for p in pages);audio_weight=sum(max(1,len(re.sub(r'\W','',s['text']))) for s in segments)
    def position(fraction):
        target=fraction*audio_weight;acc=0
        for s in segments:
            w=max(1,len(re.sub(r'\W','',s['text'])))
            if target<=acc+w:
                fraction=max(0,min(1,(target-acc)/w))
                words=s.get('quality',{}).get('wordTimes') if s.get('characterIntent') else None
                spans=[(x['start'],x['end']) for x in words or [] if x['end']>x['start']]
                if spans:
                    spoken=sum(b-a for a,b in spans);at=fraction*spoken
                    for a,b in spans:
                        if at<=b-a:return s['start']+a+at
                        at-=b-a
                return s['start']+(s['end']-s['start'])*fraction
            acc+=w
        return segments[-1]['end'] if segments else 0
    result=[];at=0
    for page in pages:
        start=position(at/max(1,weight));at+=max(1,len(page));end=position(at/max(1,weight))
        result.append({'start':round(start,3),'end':round(end,3),'text':page})
    return result

def prepare_project(source,identity=None):
    legacy=CONFIG.get('legacy_projects', {})
    p=copy.deepcopy(source)
    p['id']=identity or legacy.get('punctuationId',source['id']+'-punctuation')
    p['title']=legacy.get('punctuationTitle',source['title']+' · 标点配音')
    p['performancePlugin']={'id':'sc.performance-link','version':VERSION,'enabled':True,'intensity':.65,'captionLimit':17}
    p['dialogueStyle'].update(maxChars=17,maxLines=1,mode='zh')
    for s in p['scenes']:
        for l in s['lines']:
            if l.get('lockedAudio') or not l.get('text'):continue
            l['speechPolicy']='punctuation-v3';l['voiceStyleManual']=False
            for key in list(l):
                if key.startswith('audio') or key in ('envelope','captionCues','speechSegments','speechQuality'):l.pop(key,None)
    return p

def analyze(line,provider='fish'):
    from speech_annotation import annotate
    from speech_preflight import build_speech_plan
    provider=line.get('voiceProvider') or provider;plan=build_speech_plan(line,provider)
    units=[]
    for u in plan['units']:
        annotation=annotate({**line,'text':u['text'],'speechReading':u['readingText'],'voiceStyle':u['style'],'voiceStyleManual':True,'speechPolicy':'semantic-v5','speechRate':u['rate'],'emphasisPhrase':u['emphasisPhrase']})
        units.append({**u,'taggedText':annotation['taggedText'] if provider=='fish' else u['deliveryCaption']+'\n'+u['readingText'],'prosody':annotation['prosody']})
    source=line.get('translation') or line.get('text','');saved=line.get('captionCues',[])
    semantic=bool(line.get('captionAlignment')) and ''.join(c['text'] for c in saved)==source
    return {'plugin':'sc.performance-link','version':'performance-link-5.1' if semantic else 'performance-link-4.0','speechUnits':units,'preflight':plan,'captionPages':[c['text'] for c in saved] if semantic else caption_pages(source),'captionCues':saved if semantic else caption_cues(source,line.get('speechSegments',[])) if line.get('speechSegments') else [],
            'captionLimit':17,'coordination':'身体姿态跨句保持，情景转折时换动作；语义情绪控制表情、音量包络控制口型；预审、分段质检和整句复查共同把关，手动动画优先'}

def validate_audio(project):
    from audio_tools import audio_route
    errors=[]
    for scene in project['scenes']:
        for i,line in enumerate(scene['lines']):
            if project.get('stylePreset')=='narcissuu':
                raise RuntimeError("这个预设的本机配音模块不随仓库发布，请用默认预设")
                if line.get('lockedAudio') and line.get('audio'):
                    from core import asset_path
                    if asset_path(line['audio']).is_file() and asset_path(line.get('audioPlayback') or line['audio']).is_file():
                        continue
                if not line.get('skipTts') and not current(line):
                    errors.append(scene.get('name','')+' / '+str(i+1))
                continue
            if line.get('lockedAudio') or not line.get('text'):continue
            good=bool(line.get('audio'))
            if line.get('speechContinuity',{}).get('version')=='voice-edge-pause-budget-v8':
                from core import asset_path
                good=good and line.get('audioPostprocessReview',{}).get('passed') and line['audioPostprocessReview'].get('keptSpeechSamplesVerified') and asset_path(line['audio']).is_file() and bool(line.get('captionAlignment')) and line.get('sourceAudioFingerprint')==audio_route(line,project.get('ttsProvider','irodori'))['contentFingerprint']
            elif line.get('audioProvider')!='import':
                good=good and line.get('speechQuality',{}).get('passed') and line.get('audioFingerprint')==audio_route(line,project.get('ttsProvider','fish'))['fingerprint']
            if not good:errors.append(scene.get('name','')+' / '+str(i+1))
            elif not line.get('captionAlignment'):line['captionCues']=caption_cues(line.get('translation') or line['text'],line.get('speechSegments') if line.get('audioProvider')!='import' else [{'start':0,'end':line['audioDuration'],'text':line['text']}])
    if errors:raise ValueError('以下台词尚未通过当前文本的配音质检，请先完成生成：'+'；'.join(errors[:8]))

if __name__=='__main__':
    import argparse

    parser=argparse.ArgumentParser()
    parser.add_argument('project',nargs='?',default=CONFIG.get('legacy_projects', {}).get('punctuationSource'))
    args=parser.parse_args()
    if not args.project:parser.error('provide a project ID')
    source=read_json(PROJECTS/f'{safe_id(args.project)}.json')
    if source is None:parser.error('project not found')
    p=prepare_project(source);save_project(p)
    print('Speech units',sum(len(speech_units(l.get('text',''))) for s in p['scenes'] for l in s['lines'] if not l.get('lockedAudio')))
