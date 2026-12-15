"""Shared Japanese sentence boundaries and the established V10 Fish reading.

Do not modernize the substitutions here: the four legacy Fish variants use
these exact bytes as their recording cache keys.
"""
import re

from speech_readings import normalize_reading

# 整句括号对白去外层括号开关（默认开启；设为 False 可一键关闭回退）
ENABLE_PARENTHESIZED_DIALOGUE_UNWRAP = True

# 已知短舞台动作/发声说明词表（≤6 字且命中此表，或括号内完全无假名时，仍按舞台说明移除）
STAGE_DIRECTION_CUES = frozenset({
    'すすり泣き', '泣きながら', '小声', '小声で', 'ささやき', 'ため息',
    '深呼吸', '息を吸う', '息をのむ', '息を呑む', '笑う', '苦笑', '苦笑い',
    '微笑む', '微笑み', '咳払い', '沈黙', '間', '少し間', 'うなずく', '頷く',
    '首を振る', '目を伏せる', '俯く', '振り返る', '立ち上がる', '泣く', '涙声',
    '嗚咽', '震え声', '鼻をすする', 'くすくす', 'ふふっ', 'はぁ', 'ごくり',
    'もじもじ', 'ぽつり', 'ぼそり', 'ぼそっと', 'くすっ', '小さく笑う',
    '小さく頷く', '目を逸らす', '肩をすくめる', '息を吐く',
    '哭', '笑', '抽泣', '吸气', '停顿', '叹气', '哽咽', '低语', '沉默',
    '冷笑', '点头', '摇头', '转身', '颤抖', '轻声', '微笑', '叹息', '咳嗽',
    '停顿片刻',
})

_KANA_RE = re.compile(r'[ぁ-ゖァ-ヺ]')
_DIALOGUE_END_RE = re.compile(r'(?:[。！？!?…」』]|[ぁ-ゖァ-ヺ一-龯々ー〜～っッ])$')
_STAGE_LABEL_PREFIX_RE = re.compile(r'^[^。！？!?\s]{1,6}[:：]')
_LEAD_TAGS_RE = re.compile(r'^((?:\[[^\[\]]*\]\s*)+)')
_TRAIL_TAGS_RE = re.compile(r'((?:\s*\[[^\[\]]*\])+)$')
_INLINE_PAREN_RE = re.compile(r'（([^（）()]*)）|\(([^（）()]*)\)')


def is_stage_direction_cue(inner):
    """判断括号内文本是否仅为舞台动作/非语言提示。"""
    body = str(inner or '').strip()
    if not body:
        return True
    if not _KANA_RE.search(body):
        return True
    core = re.sub(r'^[\s。、，．！？!?…—―・]+|[\s。、，．！？!?…—―・]+$', '', body)
    return len(core) <= 6 and core in STAGE_DIRECTION_CUES


def _outer_paren_inner(text):
    """若整句被一对配对的全角/半角括号完整包住，返回去掉最外层括号后的内文，否则返回 None。"""
    s = text.strip()
    if len(s) < 2:
        return None
    pairs = {'（': '）', '(': ')'}
    open_ch = s[0]
    if open_ch not in pairs or s[-1] != pairs[open_ch]:
        return None
    close_ch = pairs[open_ch]
    depth = 0
    for idx, ch in enumerate(s):
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return s[1:-1].strip() if idx == len(s) - 1 else None
            if depth < 0:
                return None
    return None


def _is_parenthesized_dialogue_inner(inner):
    """判断去外层括号后的文本是否满足整句括号对白条件。"""
    body = str(inner or '').strip()
    if not body or is_stage_direction_cue(body):
        return False
    if _STAGE_LABEL_PREFIX_RE.match(body):
        return False
    if len(_KANA_RE.findall(body)) < 2:
        return False
    return bool(_DIALOGUE_END_RE.search(body))


def unwrap_parenthesized_dialogue(text, *, enabled=None):
    """仅对送 TTS 的文本处理括号：
    - 剥离明确的动作/非语言舞台说明括号（无假名，或 ≤6 字且在已知舞台词表内）；
    - 若剩余正文被全角/半角括号整句包裹且满足对白条件（≥2 假名、以 。！？…」或无标点结束、括号外无正文），去掉外层括号；
    - 括号外有其他正文的非舞台括号保持原样不吞音。
    """
    if text is None:
        return ''
    raw = str(text)
    active = ENABLE_PARENTHESIZED_DIALOGUE_UNWRAP if enabled is None else bool(enabled)
    if not active or not any(ch in raw for ch in '()（）'):
        return raw

    lead = ''
    trail = ''
    body = raw
    m_lead = _LEAD_TAGS_RE.match(body)
    if m_lead:
        lead = m_lead.group(1)
        body = body[len(lead):]
    m_trail = _TRAIL_TAGS_RE.search(body)
    if m_trail:
        trail = m_trail.group(1)
        body = body[:m_trail.start()]
    body = body.strip()

    def _strip_stage_cue(match):
        inner = match.group(1) if match.group(1) is not None else match.group(2)
        return '' if is_stage_direction_cue(inner) else match.group(0)

    while True:
        nxt = _INLINE_PAREN_RE.sub(_strip_stage_cue, body)
        if nxt == body:
            break
        body = nxt
    body = re.sub(r'\s{2,}', ' ', body).strip()

    if body:
        candidate = body
        unwrapped_any = False
        while True:
            inner = _outer_paren_inner(candidate)
            if inner is None:
                break
            candidate = inner
            unwrapped_any = True
        if unwrapped_any:
            if is_stage_direction_cue(candidate):
                body = ''
            elif _is_parenthesized_dialogue_inner(candidate):
                body = candidate

    if not body:
        return ''
    return f'{lead}{body}{trail}'.strip()


def spoken_body(text, pause=None, *, readings=True):
    text = re.sub(r'[♡♥☆★♪♫]', '', text).strip()
    if ENABLE_PARENTHESIZED_DIALOGUE_UNWRAP:
        text = unwrap_parenthesized_dialogue(text)
    if readings:
        text = normalize_reading(text, extended=True)
    text = re.sub(r'\.{3,}|・{3,}', '……', text)
    text = re.sub(r'(?<!…)…(?!…)', '……', text)
    text = re.sub(r'……[っッ](?=[！？!?。」』]|$)', '……', text)
    if pause:
        text = re.sub(r'^……', '', text)
        text = re.sub(r'……(?=[！？!?])', '', text)
        text = re.sub(r'……(?=[。」』]*$)', '。', text)
        text = text.replace('……', '[' + pause + ']')
    return text


def sentence_spans(text, *, ellipses=True, breaks=True):
    """Yield [start, end) spans; bracket cues are atomic, never punctuation.

    A leading ellipsis belongs to the following words. A swallowed small っ
    and closing punctuation belong to the preceding sentence. Legacy speech
    annotation can opt out of ellipsis splitting without a second tokenizer.
    """
    pattern = r'\[[^\[\]]*\]|[。！？!?]+[」』”’]*'
    if ellipses:
        pattern += r'|…+[っッ]?[。！？!?]*[」』”’]*'
    start = 0
    for match in re.finditer(pattern, text):
        token = match[0]
        if token.startswith('[') and not (breaks and token.lower() in ('[break]', '[long pause]')):
            continue
        before = re.sub(r'\[[^\]]*\]|[\s…。！？!?」』”’]', '', text[start:match.start()])
        if not before:
            continue
        yield start, match.end()
        start = match.end()
    if text[start:].strip():
        yield start, len(text)


def split_sentences(text, **options):
    return [text[start:end].strip() for start, end in sentence_spans(text, **options)]
