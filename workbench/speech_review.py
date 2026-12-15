"""Conservative, deterministic output gates; expressive quality still needs audition."""
import difflib,re

from speech_readings import comparison_numbers,normalize_reading

QA_VERSION='ja-asr-v7.1'
COMPATIBLE_QA={QA_VERSION,'ja-asr-v7','ja-asr-v6','ja-asr-v5.1'}


def qa_kana(text, reader):
    text = re.sub(r'\s+', '', comparison_numbers(normalize_reading(text, extended=True))).replace('1日', 'いちにち')
    kana = ''.join(p['hira'] for p in reader.convert(text)).lower()
    return re.sub(r'[^ぁ-んァ-ヶa-z0-9]', '', kana).replace('ー', '').replace('っ', '').translate(str.maketrans('ぁぃぅぇぉ', 'あいうえお'))


def qa_hallucination(expected, transcript):
    phrases = r'ご視聴|チャンネル登録|ご清聴'
    return bool(re.search(phrases, transcript) and not re.search(phrases, expected))

def review_reading(text):
    """Canonical spelling for explicitly written cries and elongated words."""
    text=re.sub(r'^([…\s]*)うわ[あぁー]+ん',r'\1うわ',text)
    text=re.sub(r'よかった[あぁ]+','よかった',text)
    return text

def internal_silence_gap(levels,threshold,step=.02):
    """Only a quiet gap followed by renewed voice indicates a separate onset."""
    gap=longest=0;heard_voice=False
    for value in levels:
        if value<threshold:
            if heard_voice:gap+=step
        else:
            if heard_voice:longest=max(longest,gap)
            heard_voice=True;gap=0
    return longest

def scripted_opening(text):
    """Only explicit written opening reactions can explain a separate onset."""
    return bool(re.match(r'^[…、。\s]*(?:うぅ|うう|うわ|ぐす|ひっく|えっ|あっ|ふぅ|はぁ|ハハ|はは|ふふ|フフ|あはは|アハハ|えへへ|へへ|ふっ)',text))

def written_throat_clear(text):
    spoken=re.sub(r'[\s。！？!?…、，,]+','',text)
    return bool(re.fullmatch(r'(?:コ?コホン|こ?こほん|ゴホン)',spoken))

def transcript_gate(expected,actual,logprob,compression,explicit_vocal=False):
    similarity=difflib.SequenceMatcher(None,expected,actual).ratio()
    threshold=.78 if len(expected)>=8 else .6
    edits=[]
    for kind,i,j,k,l in difflib.SequenceMatcher(None,expected,actual).get_opcodes():
        if kind!='equal':edits.append({'kind':kind,'expected':expected[i:j],'heard':actual[k:l]})
    reasons=[]
    if not explicit_vocal:
        if not actual or similarity<threshold:reasons.append('transcript-mismatch')
        if logprob<=-1.5:reasons.append('uncertain-transcription')
        if any(e['kind']=='insert' and len(e['heard'])>=max(6,len(expected)*.18) for e in edits):reasons.append('unwritten-phrase-or-repetition')
        if any(e['kind']=='delete' and len(e['expected'])>=max(6,len(expected)*.22) for e in edits):reasons.append('missing-phrase')
        opcodes=difflib.SequenceMatcher(None,expected,actual).get_opcodes()
        if opcodes and opcodes[-1][0]=='insert' and opcodes[-1][1]==len(expected):reasons.append('unwritten-ending-vocal')
    if compression>=2.7:reasons.append('repetition-or-corrupt-audio')
    return {'passed':not reasons,'similarity':round(similarity,3),'threshold':threshold,'reasons':reasons,'edits':edits}


def lora_audit(qa, host):
    """Compact result-table form used by lora_film and the mix coordinator."""
    if type(qa.get("passed")) is not bool:
        raise ValueError("missing speech QA decision")
    return {"passed": qa["passed"], "similarity": float(qa.get("similarity") or 0),
            "transcript": qa.get("transcript", ""), "qaHost": host,
            "issues": (qa.get("transcriptGate") or {}).get("reasons", [])
                      + [h.get("type") for h in qa.get("unexpectedVocalizations") or []]}
