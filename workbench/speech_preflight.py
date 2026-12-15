"""Readable delivery preflight shared by the editor and the TTS execution path."""
import hashlib,json,re
from performance_plugin import semantic_speech_units
from speech_annotation import normalize_japanese
from rhythm import speech_rate,pause_after
from speech_readings import normalize_reading

VERSION='speech-preflight-v6'
EMOTIONS={'calm':'calm','worried':'thinking','sad':'sad','crying':'sad','angry':'angry','embarrassed':'shy','relaxed':'happy','happy':'happy','surprised':'surprised','sarcastic':'thinking','confident':'calm','nervous':'thinking','whispering':'shy','grateful':'happy','confused':'thinking'}
INTENTS={'crying':'pleading','angry':'defensive','relaxed':'soft','happy':'soft','grateful':'soft','embarrassed':'affection','surprised':'reveal','sad':'concern','worried':'concern','nervous':'concern','sarcastic':'concern'}
CAPTIONS={'crying':'涙をこらえた切実な声。大切な言葉を丁寧に、語尾を震わせて話す。','sad':'悲しみを抑えた静かな声。言葉を明瞭に、自然な間を置く。','worried':'不安を抱えた問いかけ。相手の返事を待つような自然な間を置く。','angry':'強い不満をはっきり伝える、芯のある声。','embarrassed':'照れ隠しに軽く拗ねる、優しく温かな声。語尾を柔らかく落とす。','relaxed':'安心して力が抜けた温かな声。大事な言葉を丁寧に話す。','happy':'明るく喜びを伝える自然な声。','surprised':'突然の情報に驚き、確かめるように短く問い返す。','sarcastic':'感情を抑え、皮肉を含んだ落ち着いた声。','calm':'落ち着いて自然に、明瞭な日本語で話す。'}
STAGE=re.compile(r'[（(](?:哭|笑|抽泣|吸气|停顿|叹气|小声|哽咽|深呼吸|泣きながら|小声で|ため息|深呼吸|息を吸う)[）)]')


def ellipsis_reading(reading):
    """Ellipses and dashes are timing, not sound: Irodori voices them as a sustained hum."""
    r=re.sub(r'[—―]+','…',reading)
    r=re.sub(r'^[\s…、。]+','',r)
    r=re.sub(r'…+[っッ]?(?=[！？!?]+[」』]*$)','',r)
    r=re.sub(r'…+[っッ]?([」』]*)$',lambda m:'。'+m.group(1),r)
    r=re.sub(r'…+[っッ]?[。、]?',lambda m:'、',r)
    r=re.sub(r'、{2,}','、',r).replace('、。','。').replace('、！','！').replace('、？','？')
    return r or reading

def resolve_delivery(line,text):
    if line.get('speechPolicy')=='character-memory-v7':
        from memory_delivery import style_for
        style,intent=style_for(line,text);return style,'原作档案与当前情境：'+intent
    base=line.get('voiceStyle') or 'auto'
    if base=='auto':base={'sad':'sad','shy':'embarrassed','happy':'happy','thinking':'worried','surprised':'surprised','angry':'angry'}.get(line.get('emotion'),'calm')
    if line.get('voiceStyleManual'):return base,None
    context=' '.join(str(line.get(k,'')) for k in ('directionReason','translation','deliveryContext'))
    if line.get('speechPolicy')=='semantic-v6' and re.search('误会已经解除|误会解除后的',context):
        if re.search('よかった|安心|力が抜け',text):return 'relaxed','确认不会离开后的释然，语尾放松。'
        if not re.search('台本|エイプリルフール|小道具|冗談|勘違い',text) and re.search('謝|ばか|バカ|償|責任|離さない|そば|付き合|ドキドキ|涙|泣|抱|ついて',text):return 'embarrassed','揭晓后的责怪与依恋使用羞恼，避免继续使用失去对方时的哭喊。'
    if re.search('误会解除|释然|羞恼|照れ|安心',context) and re.search('バカ|ばか|ウソつき|骗子|笨蛋|混蛋|離さない',text+' '+line.get('translation','')):return 'embarrassed','释然后的责怪按羞恼处理，避免误配成强怒或喊叫。'
    unresolved=line.get('speechPolicy')=='semantic-v6' and '误会尚未解除' in context
    if not unresolved and re.search('よかった|安心|大丈夫',text) and not re.search('大丈夫じゃない|大丈夫ではない|大丈夫.*(?:ウソ|嘘|なんて)',text):return 'relaxed','安抚／放心语句使用释然语气。'
    if re.search(r'^[…\s]*(?:えっ?|はっ?|なに|何)[？?！!]',text):return 'surprised','突然的反问使用惊讶语气，避免沿用上一段忧虑或害羞。'
    if re.search('台本|エイプリルフール|勘違い',text) and re.search('[？?]',text):return 'surprised','揭晓后的反问使用短促惊讶，保留反应停顿。'
    if re.search('お願い|行かないで|一人にしない|置いていかない',text):return 'crying','挽留请求加强切实感，重点词放慢，不追加非脚本叹息。'
    if re.search('悲しい|寂しい|泣いて',text):return 'sad','悲伤语句采用克制悲伤，避免统一套用气声。'
    return base,None

def build_speech_plan(line,provider='fish'):
    original=line.get('text','').strip();issues=[];corrections=[]
    manner=line.get('voiceManner','')
    if provider=='irodori' and line.get('speechPolicy')!='character-memory-v7':
        from core import LIBRARY,read_json
        manner=read_json(LIBRARY/'voice_profiles.json',{}).get(line.get('voiceCharacter') or line.get('speaker'),{}).get('mannerOverride',manner)
    if not original:issues.append({'severity':'error','code':'empty-text','message':'没有可生成的台词。'})
    clean=STAGE.sub('',original)
    if clean!=original:corrections.append({'code':'stage-direction','message':'舞台提示与发声文本分离，保留原台本，不把提示词读出来。'})
    if original.count('「')!=original.count('」') or original.count('『')!=original.count('』'):issues.append({'severity':'warning','code':'unbalanced-quotes','message':'引号未配对，请核对台本；原文未被擅自补写。'})
    raw_tags=re.findall(r'\[([^\]]+)\]',clean)
    if raw_tags:
        allowed={'sad','happy','calm','worried','angry','surprised','embarrassed','relaxed','nervous','whispering','confident','sarcastic','soft tone','shouting','sobbing','sighing','gasping','panting','laughing','break','long-break','clear throat'}
        unknown=[tag for tag in raw_tags if tag not in allowed]
        if unknown:issues.append({'severity':'error','code':'unknown-marker','message':'无法安全解释发声标记：'+', '.join(unknown)+'；请核对后生成。'})
        clean=re.sub(r'\[(?:long-)?break\]','…',clean);clean=re.sub(r'\[[^\]]+\]','',clean)
        corrections.append({'code':'marker-normalization','message':'合并正文中的语气标记，非语言效果改为停顿或情绪，避免重复标记造成额外发声。'})
    units=[];phrases=[]
    if line.get('speechPolicy')=='character-memory-v7':
        from memory_delivery import phrase_units
        phrases=phrase_units(line,clean)
    for phrase in ([] if line.get('speechPolicy')=='character-memory-v7' else semantic_speech_units(clean)):
        sentences=re.findall(r'.+?(?:[。！？!?]+[」』”’]*|$)',phrase,re.S)
        if len({resolve_delivery(line,s)[0] for s in sentences})>1:
            grouped=[]
            for sentence in sentences:
                if grouped and len(grouped[-1]+sentence)<=60 and (resolve_delivery(line,grouped[-1])[0]==resolve_delivery(line,sentence)[0] or re.fullmatch(r'[ …]*(?:え[ぇえっ]?|は[ぁあっ]?|何|なに|あっ?)[？?！!。…]+',grouped[-1])):grouped[-1]+=sentence
                else:grouped.append(sentence)
            phrases.extend(grouped);corrections.append({'code':'emotion-turn-boundary','message':'语气转折处保留边界；极短反应与后面的问句保留必要发音上下文。'})
        else:phrases.append(phrase)
    for index,text in enumerate(phrases):
        if len(text)>90:issues.append({'severity':'error','code':'unsafe-long-phrase','message':f'第{index+1}段缺少可靠停顿边界，请补充标点后生成。'})
        style,reason=resolve_delivery(line,text)
        if reason:corrections.append({'code':'delivery-context','unit':index+1,'message':reason})
        reading=normalize_reading(normalize_japanese(text),extended=line.get('speechPhrasing')=='phrase-v10')
        if line.get('speechPolicy')=='character-memory-v7':
            from memory_delivery import READINGS
            for written,spoken in READINGS.items():reading=reading.replace(written,spoken)
            reading=re.sub(r'[♡♥☆★♪♫]+','',reading)
            if line.get('speechContextRepair'):reading=reading.replace('台本','だいほん')
            if re.search(r'だろ[…ー]+[。！？!?」』]*$',reading):reading=re.sub(r'だろ(?=[…ー]+[。！？!?」』]*$)','だろう',reading)
        if line.get('speechPhrasing')=='phrase-v10':
            spoken=ellipsis_reading(reading)
            if spoken!=reading:reading=spoken;corrections.append({'code':'ellipsis-is-pause','unit':index+1,'message':'省略号不送入语音模型（会被念成哼声），改为停顿：句首删除、句中改「、」、句尾改「。」，停顿由pauseAfter控制。'})
        if line.get('speechPolicy') in ('semantic-v6','character-memory-v7') and reading.endswith(('、','，',',')):
            reading=reading[:-1]+'。';corrections.append({'code':'chunk-stop','unit':index+1,'message':'切块边界提示模型收音，字幕逗号和连接停顿保留，减少模型擅自补话。'})
        if not re.search(r'[\w一-龯ぁ-んァ-ヶ]',reading) or re.fullmatch(r'[っッ…、。！？!?\s]+',reading):issues.append({'severity':'error','code':'no-voiced-content','message':f'第{index+1}段只有停顿或吞音提示，请补上实际台词。'})
        if reading!=text:corrections.append({'code':'reading-normalization','unit':index+1,'message':'仅修正生成用读音或标点形式，字幕与原台词保留。'})
        rate=speech_rate({**line,'voiceStyle':style},text);focal=next((p for p in ['一人にしないで','行かないで','お願い','絶対'] if p in reading),None)
        if style=='embarrassed':focal=None
        caption='自然で明瞭な日本語。'+manner+CAPTIONS.get(style,CAPTIONS['calm'])
        if focal:caption+='切実な願いの核心を丁寧に強調する。'
        emotion=line.get('emotion','thinking') if style in ('worried','nervous') else EMOTIONS.get(style,line.get('emotion','calm'))
        gap=pause_after(text,style)
        if units and units[-1]['style']!=style:units[-1]['pauseAfter']=max(.62,units[-1]['pauseAfter'])
        unit={'text':text,'readingText':reading,'style':style,'emotion':emotion,'actingIntent':INTENTS.get(style,'neutral'),'rate':rate,'pauseAfter':gap,'emphasisPhrase':focal,'deliveryCaption':caption,'expectedNonverbal':bool(re.fullmatch(r'[うぅわあぁえぇおぉんっくすひぐふはー—…。、！？!?\s]+',text))}
        if line.get('speechPolicy')=='character-memory-v7':
            from memory_delivery import delivery_control
            unit.update(delivery_control(line,text))
            if re.fullmatch(r'(?:コホン|こほん|ゴホン|コ、コホン|こ、こほん)[。！？!…\s]*',text):
                unit.update(readingText='コホン。',expectedNonverbal=True,deliveryCaption='短く一度だけ、軽く咳払いをする。')
                corrections.append({'code':'written-throat-clearing','unit':index+1,'message':'台本内的清嗓单独处理，不与后续长句连读。'})
        units.append(unit)
    if not units:issues.append({'severity':'error','code':'no-spoken-phrase','message':'这里只包含舞台提示，请填写实际台词或使用音效轨道。'})
    if len(units)<len(re.findall('[、，]',original))+1:corrections.append({'code':'context-preserved','message':'保留自然语句上下文，不按每个逗号或字幕页反复拆声。'})
    payload={'version':VERSION,'provider':provider,'originalText':original,'units':units,'issues':issues,'corrections':corrections,'status':'blocked' if any(i['severity']=='error' for i in issues) else 'corrected' if corrections else 'ready'}
    if line.get('speechPolicy')=='character-memory-v7':payload.update(version='speech-preflight-v7',characterEvidence=line.get('memoryDelivery'),referenceSamples=[x['sampleId'] for x in line.get('speechReferences',[])])
    payload['digest']=hashlib.sha256(json.dumps({'version':payload['version'],'provider':provider,'units':units},ensure_ascii=False,sort_keys=True).encode()).hexdigest()[:24]
    return payload

def assert_preflight(plan):
    if plan['status']=='blocked':raise ValueError('配音预审未通过：'+'；'.join(i['message'] for i in plan['issues'] if i['severity']=='error'))

def preflight_project(project,provider=None):
    reports=[]
    for si,scene in enumerate(project['scenes']):
        for li,line in enumerate(scene['lines']):
            if line.get('lockedAudio') or not line.get('text'):continue
            engine=line.get('voiceProvider') or provider or project.get('ttsProvider','irodori')
            plan=build_speech_plan(line,engine);line['speechPreflight']=plan
            styles={u['style'] for u in plan['units']};emotions={u['emotion'] for u in plan['units']}
            line.pop('deliveryEmotion',None);line.pop('deliveryIntent',None)
            if len(emotions)==1:line['deliveryEmotion']=next(iter(emotions))
            if len(styles)==1:
                line['deliveryIntent']=INTENTS.get(next(iter(styles)),'neutral')
            reports.append({'scene':si,'line':li,'lineId':line['id'],'provider':engine,**plan})
    return {'version':VERSION,'lines':reports,'summary':{'lines':len(reports),'blocked':sum(p['status']=='blocked' for p in reports),'autoCorrected':sum(p['status']=='corrected' for p in reports),'units':sum(len(p['units']) for p in reports)}}
