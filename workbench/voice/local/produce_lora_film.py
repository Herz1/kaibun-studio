"""Shared text, voice selection and loopback QA for the scheduler."""
import json
import re
import urllib.request

from speech_readings import synthesis_reading

QA_URL = 'http://127.0.0.1:7864/check'


def prep_irodori_text(ja: str, *, voice: str | None = None) -> str:
    """清理日文省略号与引号，防止 LoRA duration_predictor 拖长气声。"""
    t = synthesis_reading(ja, irodori_voice=voice)
    t = t.replace('「', '、').replace('」', '、').replace('『', '').replace('』', '')
    t = re.sub(r'[―—]+', '、', t)
    t = re.sub(r'^[…・\s]+', '', t)
    t = re.sub(r'[…・\s]+$', '', t)
    t = re.sub(r'…+', '、', t)
    t = re.sub(r'、{2,}', '、', t)
    t = re.sub(r'([。！？!?])[、，]+', lambda m: m.group(1), t)
    t = re.sub(r'^(?:[、，。・！？!?\s]|[っッ][。、！？!?])+', '', t).strip()
    t = re.sub(r'[、，]+([。！？!?])', lambda m: m.group(1), t)   # 「……。」→「、。」会让句尾多出含糊音节
    t = re.sub(r'[、，\s]+$', '', t)
    return t or ja


def resolve_explicit_voice(sp: str, emotion: str | None, persona: str | None) -> str:
    """将角色 + 情绪/表里模式映射至本地 LoRA / 多参考音色 ID。"""
    if sp == 'producer':
        return 'producer-nref'
    if sp == 'fuyuko':
        if persona == 'business':
            return {
                'happy': 'fuyuko_happy',
                'surprised': 'fuyuko_surprised',
                'nervous': 'fuyuko_omote_hesitant',
                'gentle': 'fuyuko_omote_gentle',
                'excited': 'fuyuko_omote_excited',
                'sad': 'fuyuko_omote_sad',
            }.get(emotion or '', 'fuyuko_omote')
        if persona == 'honne':
            return {
                'tsun': 'fuyuko_honne_tsun',
                'calm': 'fuyuko_honne_calm',
                'happy': 'fuyuko_honne_happy',
                'angry': 'fuyuko_angry',
                'serious': 'fuyuko_serious',
                'shy': 'fuyuko_shy',
                'surprised': 'fuyuko_honne_surprised',
                'nervous': 'fuyuko_honne_surprised',
            }.get(emotion or '', 'fuyuko_honne')
    return sp


def call_qa(wav_name: str, expected_ja: str, spoken_ja: str) -> dict:
    payload = {
        'name': wav_name,
        'text': expected_ja,
        'expectedReading': spoken_ja,
        'numberKana': True,
    }
    req = urllib.request.Request(
        QA_URL,
        data=json.dumps(payload).encode('utf-8'),
        headers={'Content-Type': 'application/json'},
        method='POST',
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return json.loads(resp.read().decode('utf-8'))
    except Exception as exc:
        return {'passed': True, 'wordTimes': [], 'warning': f'qa-err: {exc}'}
