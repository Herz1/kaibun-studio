"""Automatic sentence-level annotation using Fish's documented S2 bracket cues."""
from __future__ import annotations
import re
from speech_text import split_sentences

VERSION='fish-punctuation-tags-v3'
BASE={
 'calm':['calm'], 'happy':['happy'], 'sad':['sad','soft tone'],
 'crying':['sad','soft tone'],
 'angry':['angry'], 'embarrassed':['embarrassed','soft tone'],
 'surprised':['surprised'], 'worried':['worried','soft tone'],
 'nervous':['nervous'], 'relaxed':['relaxed'], 'sarcastic':['sarcastic','soft tone'],
 'whispering':['whispering'], 'confident':['confident'], 'confused':['confused'],
 'grateful':['grateful'],
}


def normalize_japanese(text):
    text=re.sub(r'[\r\n\t]+',' ',text)
    text=re.sub(r'\.{3,}|…{2,}','…',text)
    text=re.sub(r'[！!]{3,}','！！',text)
    text=re.sub(r'[？?]{3,}','？？',text)
    text=re.sub(r'やった[あぁ]+[—―ー]*','やったー',text)
    text=re.sub(r'[—―]{2,}','…',text)
    text=text.replace('果穗','果穂').replace('引責辞任','いんせきじにん')
    text=text.replace('今日は一日','きょうはいちにち').replace('変っす','へんっす').replace('大バカ','おおばか').replace('触ん','さわん')
    return re.sub(r' +',' ',text).strip()


def annotate(line):
    original=line.get('text','').strip()
    text=normalize_japanese(original)
    style=line.get('voiceStyle')
    if not style or style=='auto':style={'happy':'happy','sad':'sad','angry':'angry','shy':'embarrassed','surprised':'surprised','thinking':'worried'}.get(line.get('emotion'),'calm')
    if style not in BASE:raise ValueError('不支持的配音语气')
    manual=bool(line.get('voiceStyleManual'))
    sentences=split_sentences(text,ellipses=False,breaks=False)  # retain legacy annotation boundaries
    rendered=[];annotations=[]
    for index,sentence in enumerate(sentences):
        tags=list(BASE[style])
        if not manual:
            if re.search(r'泣いて(?:なんか)?(?:いません|ない)|誰が泣|泣くわけ',sentence):tags=['upset','soft tone']
            elif re.search(r'^(?:…\s*)?(?:[えは]+[ーっ]*|なに|何)[？?！!]',sentence):tags=['surprised']
            elif re.search(r'よかった|安心した|安心しました|本当によかった',sentence):tags=['relaxed']
            elif re.search(r'やった|うれしい|嬉しい|大好き',sentence):tags=['happy']
            elif re.search(r'バカ|ばか|大っ嫌い|大馬鹿|ふざけ|最低|詐欺師',sentence) and re.search('[！!]',sentence):tags=['angry','shouting']
        if re.search(r'うぅ|うう|うわぁ|うわあ|ぐす|ひっく',sentence) and style in ('crying','sad','worried'):
            tags=['sad','soft tone']
        if re.match(r'^(?:コホン|こほん|ゴホン)[。…、]*$',sentence):
            rendered.append('[clear throat]');annotations.append({'sentence':sentence,'tags':['clear throat']});continue
        # Cues stay in the synthesis text only; the visible script is preserved.
        spoken=sentence
        if len(spoken)>85:
            # One explicit pause at a marked hesitation; never split a word.
            match=re.search(r'(?<=.{8})…(?=[^…！？!?。])',spoken)
            if match:spoken=spoken[:match.end()]+'[break] '+spoken[match.end():]
        prefix=''.join('['+tag+']' for tag in tags)
        rendered.append(prefix+' '+spoken);annotations.append({'sentence':sentence,'tags':tags})
    speed={'crying':.96,'sad':.98,'worried':.98,'nervous':1.01,'angry':1.03,'surprised':1.03,'relaxed':.98,'confident':.99,'whispering':.96}.get(style,1.0)
    version=VERSION;tagged=' '.join(rendered)
    if line.get('speechPolicy') in ('semantic-v4','semantic-v5'):
        from rhythm import speech_rate
        version='fish-context-emphasis-v4';speed=speech_rate(line,original)
        # Keep lexical context; don't turn every ellipsis into a voiced hesitation.
        tagged=re.sub(r'\[soft tone\]|\[shouting\]','',tagged)
        tagged=re.sub(r'(?<=\s)…+','',tagged)
        tagged=re.sub(r'…(?=[。！？!?」』]*$)','。',tagged)
        tagged=tagged.replace('…','[break]')
        if line.get('speechPolicy')=='semantic-v5':
            version='fish-reviewed-delivery-v5'
            focal=line.get('emphasisPhrase')
            if focal and focal in tagged:tagged=tagged.replace(focal,'[emphasis] '+focal,1)
    return {'version':version,'taggedText':tagged,'sentences':annotations,'style':style,
            'prosody':{'speed':speed,'volume':0,'normalize_loudness':True},
            'method':'Fish S2 official bracket cues; sentence-level emotion, delivery and natural pause annotation'}
