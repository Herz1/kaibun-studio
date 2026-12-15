"""旧工程有意保留稀疏字段，历史实测与新编创作输入分别存储。"""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re
from . import model

TOP = {'id':'id','title':'title','ttsProvider':'voiceEngine','dialogueStyle':'style.dialogue',
       'revisionOf':'revisionOf','voiceReuse':'voiceReuse',
       'voicelessSpeakers':'voicelessSpeakers','voicelessCue':'voicelessCue'}
SCENE = {'id':'id','name':'title','act':'act','background':'set.background','bgFilter':'set.filter',
         'transition':'set.transitionIn','chapterCard':'set.card','bgm':'music.bgm',
         'musicDrops':'music.drops','stagingNotes':'notes'}
BEAT = {'id':'id','speaker':'speaker','text':'sub.ja','translation':'sub.zh','captionFx':'sub.fx',
        'captionEmphasis':'sub.emphasis','motion':'act.motion','camera':'act.camera','fx':'act.fx',
        'actorCues':'act.stage','cg':'act.overlay.cg','prop':'act.overlay.prop','noticeCard':'act.overlay.notice',
        'phoneChat':'act.overlay.phone','emotion':'face.expr','face':'face.animation','eyeDirection':'face.eye',
        'actingCues':'face.cues','faceOverlay':'face.overlay','voiceProvider':'voice.engine',
        'voiceCharacter':'voice.character','voiceStyle':'voice.emotion','fishText':'voice.tags',
        'voiceReverb':'voice.reverb','monologue':'voice.monologue','preGap':'timing.pre','postGap':'timing.post',
        'actingNotes':'notes','soundCues':'sfx','hideSpeaker':'style.speakerLabel',
        'speed':'voice.speed','temperature':'voice.temperature','topP':'voice.topP','preserveDynamics':'voice.preserveDynamics'}
# 旧工程仍可原样保留扩展字段。新工单生成的显式舞台指令在编译时覆盖相应值。
SCENE_DIRECTIONS = {**SCENE, 'bgmHint':'music.hint', 'bgmToast':'music.toast'}
BEAT_DIRECTIONS = {**BEAT, **{k:k for k in ('addressee','persona','personaLabel','voiceStyleManual','musicCues')}}
MEASURED = {'envelope','speechSegments','captionCues','captionAlignment','duration','fishTake','irodoriTake',
            'continuityWholeReview','speechPreflight','timingWords','wordTimes','audit'}


def mapped(raw, mapping):
    result = {'legacy':{}, '_src':{}, '_lock':[]}
    for key,value in raw.items():
        path = mapping.get(key)
        if path:
            model.assign(result,path.split('.'),value)
            result['_src'][path] = 'human'
        else:
            result['legacy'][key] = value
    return result


def manual_pages(line):
    alignment = line.get('captionAlignment') or {}
    return line.get('captionCuesManual') is True or alignment.get('by') == 'human' or alignment.get('manual') is True


def split_line(line):
    measured = {k:v for k,v in line.items() if k.startswith('audio') or k in MEASURED}
    raw = {k:v for k,v in line.items() if k not in measured}
    mapping = BEAT
    if 'fishText' in raw and model.tag_errors(line['text'], raw['fishText']):
        # 历史请求可能采用旧读音、旧停顿规范，只保留原始请求供旧工程重建。
        mapping = {k:v for k,v in BEAT.items() if k != 'fishText'}
    beat = mapped(raw,mapping)
    if manual_pages(line) and isinstance(measured.get('captionCues'),list):
        beat['sub']['pages'] = [dict(zh=p['text'], **{k:v for k,v in p.items() if k!='text'}) for p in measured.pop('captionCues')]
        beat['_src']['sub.pages'] = 'human'
    return beat,measured


def convert(project, *, fresh=False):
    sb = {**model.new(project['id']), **mapped({k:v for k,v in project.items() if k!='scenes'},TOP)}
    measured, rename = {}, {}
    for source in project['scenes']:
        scene = mapped({k:v for k,v in source.items() if k!='lines'},SCENE)
        if fresh:
            scene['id'] = model.scene_id(sb['scenes'])
        scene['beats'] = []
        for line in source['lines']:
            beat, data = split_line(line)
            if fresh:
                old = beat['id']
                beat['id'] = model.beat_id(scene)
                rename[old] = beat['id']
            if data:
                measured[beat['id']] = data
            scene['beats'].append(beat)
        sb['scenes'].append(scene)
    if fresh:
        remap_line_ids(sb,rename)
    return model.validate(sb), measured


def from_project(path):
    return convert(model.read(Path(path)))


def from_bilingual(path):
    return bilingual_text(Path(path).read_text('utf-8-sig'))


def bilingual_text(text):
    from bilingual_project import prepare
    # prepare 经 director.make_project 调用群像台本的 parse_bilingual，并保留分支旧格式。
    project, _ = prepare(text, 'zz-bilingual')
    return convert(project,fresh=True)


def from_owned_draft(raw,identity,kind='auto',*,revision_of=None):
    from . import markup

    encoding='utf-16' if raw.startswith((b'\xff\xfe',b'\xfe\xff')) else 'utf-8-sig'
    text=raw.decode(encoding).replace('\r\n','\n')
    if not text.strip():
        raise ValueError('草稿为空')
    if kind=='auto':
        if re.search(r'^== .+',text,re.M) and re.search(r'^.+[:：].*\|\|',text,re.M):
            kind='markup'
        elif re.search(r'^\s*-\s*\*\*【中文对照】\*\*',text,re.M) or re.search(r'\*\*[^\n]+[（(]日语语音[）)]\*\*',text):
            kind='bilingual'
        else:
            kind='text'
    if kind=='markup':
        sb,measured=markup.parse(text,identity),{}
    elif kind=='bilingual':
        sb,measured=bilingual_text(text)
    elif kind=='text':
        sb,measured=model.new(identity),{}
        scene=dict(id='s01',title='用户草稿',beats=[])
        for index,paragraph in enumerate(re.split(r'\n[ \t]*\n',text),1):
            if body:=paragraph.strip():
                scene['beats'].append(dict(id=f'p{index:04}',speaker='narrator',sub=dict(ja=body,zh=body)))
        sb['scenes']=[scene]
    else:
        raise ValueError('未知草稿格式 '+str(kind))
    sb['id']=identity
    if revision_of and not sb.get('revisionOf'):
        sb['revisionOf']=model.safe_id(revision_of)
    beats=[beat for scene in sb['scenes'] for beat in scene['beats']]
    if not beats:
        raise ValueError('草稿内没有可导入的台词')
    rename,paragraphs={},[]
    for index,beat in enumerate(beats,1):
        body=beat['sub']['ja'] if kind=='text' else json.dumps([beat['speaker'],beat['sub']['ja'],beat['sub']['zh']],
                                                              ensure_ascii=False,separators=(',',':'))
        label=f'p{index:04}-'+sha256(body.encode()).hexdigest()[:10]
        paragraphs.append('draft:'+label.replace('-',':',1))
        rename[beat['id']]=label
        beat['id']=label
        fields=('speaker','sub.ja','sub.zh')
        beat.setdefault('_src',{}).update(dict.fromkeys(fields,'human'))
        beat['_lock']=list(dict.fromkeys([*beat.get('_lock',[]),*fields]))
    for scene in sb['scenes']:
        remap_line_ids(scene,rename)
    return model.validate(sb),{rename[k]:v for k,v in measured.items()},paragraphs


def remap_line_ids(item,rename):
    if isinstance(item,list):
        for child in item:
            remap_line_ids(child,rename)
    if isinstance(item,dict):
        for key,value in item.items():
            if key=='lineId' and isinstance(value,str):
                item[key]=rename.get(value,value)
            else:
                remap_line_ids(value,rename)


def clone_storyboard(source_sb,target_id,*,revision_of=None,voice_reuse=None):
    cloned=deepcopy(source_sb)
    cloned['id']=model.safe_id(target_id)
    cloned['revisionOf']=model.safe_id(revision_of or source_sb['id'])
    if voice_reuse is not None:
        cloned['voiceReuse']=bool(voice_reuse)
    return model.validate(cloned)
