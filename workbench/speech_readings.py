"""Pronunciation overrides shared by synthesis preflight and Japanese ASR review."""
import re
import unicodedata

from character_dictionary import TTS_CONTEXT, TTS_NAMES

# Keep the visible script intact. 保留旧版 V8 音频指纹兼容字典（extended=False 使用）。
NAMES = {
    '真乃': 'まの', '灯織': 'ひおり', '灯织': 'ひおり', '恋鐘': 'こがね', '恋钟': 'こがね',
    '摩美々': 'まみみ', '咲耶': 'さくや', '結華': 'ゆいか', '结华': 'ゆいか', '霧子': 'きりこ', '雾子': 'きりこ',
    '果穂': 'かほ', '果穗': 'かほ', '智代子': 'ちよこ', '樹里': 'じゅり', '树里': 'じゅり',
    '凛世': 'りんぜ', '夏葉': 'なつは', '夏叶': 'なつは', '甘奈': 'あまな', '甜花': 'てんか',
    '千雪': 'ちゆき', '冬優子': 'ふゆこ', '冬优子': 'ふゆこ', '愛依': 'めい', '爱依': 'めい',
    '円香': 'まどか', '圆香': 'まどか', '小糸': 'こいと', '雛菜': 'ひなな', '雏菜': 'ひなな',
    '美琴': 'みこと', '羽那': 'はな', '天井努': 'あまいつとむ',
}


def _eidolon_readings():
    """从 eidolon-sc readings.toml 读取全名/姓氏/组合读音并过滤易歧义词条。"""
    try:
        from pathlib import Path
        snapshot = Path(__file__).with_name("qa_readings.json")
        if snapshot.is_file():
            import json
            return json.loads(snapshot.read_text(encoding="utf-8"))
        from core import SOURCE
        raw = (SOURCE / 'characters/readings.toml').read_text('utf-8')
    except Exception:
        return {}
    out = {}
    ambiguous = {'田中', '鈴木', '大崎', '市川', '和泉', '七草', '283'}
    for written, kana in re.findall(r'written\s*=\s*"([^"]+)"\s+kana\s*=\s*"([^"]*)"', raw):
        if len(written) >= 2 and kana and written not in ambiguous:
            out[written] = kana.replace(' ', '')
    return out


# phrase-v10 与 ASR 质检使用的完整防错词典（手工防错字典 TTS_NAMES 优先于 readings.toml）
EXTENDED = {**_eidolon_readings(), **TTS_NAMES}
CONTEXT = [*TTS_CONTEXT]
_SORTED_LEGACY_NAMES = sorted(NAMES.items(), key=lambda x: -len(x[0]))
_SORTED_EXTENDED = sorted(EXTENDED.items(), key=lambda x: -len(x[0]))

# Additional attested surfaces from 283 Story Studio (2026-11-17).
_READINGS_283 = {
    '櫻木 真乃': 'さくらぎまの',
    '風野 灯織': 'かざのひおり',
    '八宮 めぐる': 'はちみやめぐる',
    '月岡 恋鐘': 'つきおかこがね',
    '田中 摩美々': 'たなかまみみ',
    '白瀬 咲耶': 'しらせさくや',
    '三峰 結華': 'みつみねゆいか',
    '幽谷 霧子': 'ゆうこくきりこ',
    '小宮 果穂': 'こみやかほ',
    '園田 智代子': 'そのだちよこ',
    '西城 樹里': 'さいじょうじゅり',
    '杜野 凛世': 'もりのりんぜ',
    '有栖川 夏葉': 'ありすがわなつは',
    '大崎 甘奈': 'おおさきあまな',
    '大崎 甜花': 'おおさきてんか',
    '桑山 千雪': 'くわやまちゆき',
    '芹沢 あさひ': 'せりざわあさひ',
    '黛 冬優子': 'まゆずみふゆこ',
    '和泉 愛依': 'いずみめい',
    '浅倉 透': 'あさくらとおる',
    '樋口 円香': 'ひぐちまどか',
    '福丸 小糸': 'ふくまるこいと',
    '市川 雛菜': 'いちかわひなな',
    '七草 にちか': 'ななくさにちか',
    '緋田 美琴': 'あけたみこと',
    '斑鳩 ルカ': 'いかるがるか',
    '鈴木 羽那': 'すずきはな',
    '郁田 はるき': 'いくたはるき',
    '七草 はづき': 'ななくさはづき',
    '天井 努': 'あまいつとむ',
    '２８３プロダクション': 'つばさプロダクション',
    '２８３プロ': 'つばさプロ',
    '283事務所': 'つばさじむしょ',
    '２８３事務所': 'つばさじむしょ',
}


# Match a complete agency spelling without capturing a number suffix or producer.
_AGENCY_283 = re.compile(r'(?<![0-9０-９])(?:' + '|'.join(
    re.escape(s) for s in sorted(_READINGS_283,key=len,reverse=True) if s.startswith(('283','２８３'))
) + r')(?!デューサー)')
_NAMES_283 = re.compile('|'.join(
    re.escape(s) for s in sorted(_READINGS_283,key=len,reverse=True) if not s.startswith(('283','２８３'))
))


# 人名读音词边界保护开关（默认开启；设为 False 可一键回退到无边界直接替换）
ENABLE_NAME_BOUNDARY_GUARD = True

_KANJI_CHAR_RE = re.compile(r'[一-龯々ヶ]')
_NAME_KANJI_SUFFIX = r'(?:先輩|様|君|殿|氏|家|姉妹)'
_BOUNDED_MAMIMI_RE = re.compile(
    r'(?<![一-龯々ヶ])摩美美(?=' + _NAME_KANJI_SUFFIX + r'|(?![一-龯々ヶ]))'
)
# 单字角色名「透」的严格边界正则：前非汉字且非「見え」，后接称呼/助词/标点/空白/句尾（拦截透明/見透かす/透き通る/透く/透し/透膜/清透等）
_TORU_BOUNDED_RE = re.compile(
    r'(?<![一-龯々ヶ])(?<!見え)透'
    r'(?=(?:ちゃん|さん|先輩|さま|様|くん|君|っち|殿|氏'
    r'|は|が|を|に|と|の|も|へ|で|や|だ|って|なら|だけ|まで|から|より|ね|よ|な|ぞ|さ|でしょ|でしょう|じゃ'
    r'|か(?![すしせそ])'
    r'|[、。，．！？!?…—―「」『』（）()\s]|$))'
)


def _character_name_keys():
    """从现有读音表（NAMES / TTS_NAMES 角色段 / readings.toml）派生需要词边界保护的人名键，不新增读音。"""
    keys = set(NAMES.keys())
    for key in TTS_NAMES:
        keys.add(key)
        if key == '天井努':
            break
    for key in _eidolon_readings():
        if _KANJI_CHAR_RE.search(key) and not key.startswith(('283', '放課後')):
            keys.add(key)
    return keys


def _compile_bounded_names(mapping):
    parts = []
    for name in sorted(mapping, key=lambda s: (-len(s), s)):
        pre = r'(?<![一-龯々ヶ])' if _KANJI_CHAR_RE.match(name[0]) else ''
        post = (r'(?=' + _NAME_KANJI_SUFFIX + r'|(?![一-龯々ヶ]))') if _KANJI_CHAR_RE.match(name[-1]) else ''
        parts.append(pre + re.escape(name) + post)
    return re.compile('|'.join(parts)) if parts else None


_CHARACTER_NAME_KEYS = _character_name_keys()
_BOUNDED_NAME_MAP = {k: v for k, v in EXTENDED.items() if k in _CHARACTER_NAME_KEYS}
_BOUNDED_NAME_RE = _compile_bounded_names(_BOUNDED_NAME_MAP)
_EXTENDED_NON_NAME_ITEMS = [(k, v) for k, v in _SORTED_EXTENDED if k not in _CHARACTER_NAME_KEYS]
_BOUNDED_NAMES_283 = _compile_bounded_names({
    k: v for k, v in _READINGS_283.items() if not k.startswith(('283', '２８３'))
})


def replace_bounded_names(text, *, enabled=None):
    """对现有读音表中的角色人名执行带前后字符边界的单次最长优先替换。"""
    active = ENABLE_NAME_BOUNDARY_GUARD if enabled is None else bool(enabled)
    if not active:
        for name, reading in sorted(_BOUNDED_NAME_MAP.items(), key=lambda x: -len(x[0])):
            text = text.replace(name, reading)
        return text
    if _BOUNDED_NAME_RE is None:
        return text
    return _BOUNDED_NAME_RE.sub(lambda match: _BOUNDED_NAME_MAP[match[0]], text)


def normalize_reading(text, extended=False, *, irodori_voice=None):
    """将日语台本转为无歧义语音读音文本（extended=True 启用完整防错词典；False 兼容 V5/V8 历史工程指纹）。"""
    if extended and any(ch in text for ch in '()（）'):
        from speech_text import unwrap_parenthesized_dialogue
        text = unwrap_parenthesized_dialogue(text)
    protected = {}
    if irodori_voice is not None:
        text, protected = _protect_irodori_names(text, irodori_voice)
    if extended and ENABLE_NAME_BOUNDARY_GUARD:
        text = _BOUNDED_MAMIMI_RE.sub('まみみ', text)
    else:
        text = text.replace('摩美美', 'まみみ')
    text = re.sub(r'(プロデューサー|あなた' + ('|貴方' if extended else '') + r')様', r'\1さま', text)
    if extended:
        names_283_pattern = _BOUNDED_NAMES_283 if ENABLE_NAME_BOUNDARY_GUARD else _NAMES_283
        for pattern in (names_283_pattern, _AGENCY_283):
            text = pattern.sub(lambda match: _READINGS_283[match[0]], text)
    if extended and ENABLE_NAME_BOUNDARY_GUARD:
        text = replace_bounded_names(text)
        for name, reading in _EXTENDED_NON_NAME_ITEMS:
            text = text.replace(name, reading)
    else:
        for name, reading in (_SORTED_EXTENDED if extended else _SORTED_LEGACY_NAMES):
            text = text.replace(name, reading)
    if extended:
        for pattern, reading in CONTEXT:
            if ENABLE_NAME_BOUNDARY_GUARD and reading == 'とおる' and '透' in pattern:
                text = _TORU_BOUNDED_RE.sub(reading, text)
            else:
                text = re.sub(pattern, reading, text)
    else:
        text = text.replace('283プロ', 'つばさプロ')
    text = text.replace('四月一日', 'しがつついたち').replace('4月1日', 'しがつついたち')
    # 句末省略号后的独立吞音「……っ」仅作语气停顿，不单独发促音节（不误伤「〜っす」）
    text = re.sub(r'…+[っッ](?=[。！？!?」』]|$)', '', text)
    return text.translate(str.maketrans(protected)) if protected else text

def comparison_numbers(text):
    """Normalize ASR digit spellings, without changing the synthesis script."""
    text=unicodedata.normalize('NFKC',text)
    def kanji(m):
        n=int(m[0]);digits='〇一二三四五六七八九';out=''
        if n==0:return '零'
        for value,unit in [(1000,'千'),(100,'百'),(10,'十')]:
            digit,n=divmod(n,value)
            if digit:out+=(digits[digit] if digit>1 else '')+unit
        return out+(digits[n] if n else '')
    return re.sub(r'\d{1,4}(?=人|倍|分|秒|歳|才|円|回|枚|歩)',kanji,text)


DIGIT_KANA = ('ぜろ', 'いち', 'に', 'さん', 'よん', 'ご', 'ろく', 'なな', 'はち', 'きゅう')
HUNDREDS = ('', 'ひゃく', 'にひゃく', 'さんびゃく', 'よんひゃく', 'ごひゃく', 'ろっぴゃく',
            'ななひゃく', 'はっぴゃく', 'きゅうひゃく')
THOUSANDS = ('', 'せん', 'にせん', 'さんぜん', 'よんせん', 'ごせん', 'ろくせん',
             'ななせん', 'はっせん', 'きゅうせん')
LARGE_UNITS = ('', 'まん', 'おく', 'ちょう', 'けい', 'がい')
NUMBER = re.compile(r'\d+(?:[,，]\d{3}(?!\d))*(?:[.．]\d+)?')


def integer_kana(digits):
    if (len(digits) > 1 and digits.startswith('0')) or len(digits) > 4 * len(LARGE_UNITS):
        return ''.join(DIGIT_KANA[int(digit)] for digit in digits)
    value = int(digits)
    if not value:
        return DIGIT_KANA[0]
    groups = []
    for unit in LARGE_UNITS:
        value, group = divmod(value, 10000)
        if group:
            thousands, rest = divmod(group, 1000)
            hundreds, rest = divmod(rest, 100)
            tens, ones = divmod(rest, 10)
            tens_kana = (DIGIT_KANA[tens] if tens > 1 else '') + 'じゅう' if tens else ''
            groups.append(THOUSANDS[thousands] + HUNDREDS[hundreds] + tens_kana
                          + (DIGIT_KANA[ones] if ones else '') + unit)
        if not value:
            break
    return ''.join(reversed(groups))


# Irodori spelling tests are keyed by requested voice and the complete name form.
# Native kana readings remain the comparison form for ASR and other synthesizers.
IRODORI_NAME_FORMS = {
    ('amana', '甘奈'): 'アマナ、',
    ('producer-nref', '冬優子'): 'フユコ',
    ('mei', '冬優子ちゃん'): 'フユコチャン',
}
_IRODORI_HONORIFIC = re.compile(r'ちゃ(?:ー)?ん|さ(?:ー)?ん|さま|様|くん|君|たん|先輩|リーダー|っち')


def _protect_irodori_names(text, voice):
    forms = {name: written for (speaker, name), written in IRODORI_NAME_FORMS.items() if speaker is None}
    forms.update({name: written for (speaker, name), written in IRODORI_NAME_FORMS.items() if speaker == voice})
    if not forms:
        return text, {}
    pattern = _compile_bounded_names(forms)
    protected = {}

    def protect(match):
        if _IRODORI_HONORIFIC.match(text, match.end()):
            return match[0]
        token = chr(0xE000 + len(protected))
        while token in text or token in protected:
            token = chr(ord(token) + 1)
        protected[token] = forms[match[0]]
        return token

    return pattern.sub(protect, text), protected


def synthesis_reading(text, *, irodori_voice=None):
    text = ''.join(str(unicodedata.decimal(ch)) if ch.isdecimal() else ch for ch in text)
    text = normalize_reading(text, extended=True, irodori_voice=irodori_voice)
    text = re.sub(r'(?<!\d)([479])時(?!間)', lambda m: {'4': 'よじ', '7': 'しちじ', '9': 'くじ'}[m[1]], text)
    text = re.sub(r'(?<=\d)時(?!間)', 'じ', text)
    # 日期：5月12日 → ごがつじゅうににち（4/7/9 月与 1–10、14、20、24 日的特殊读法）
    days = {1: 'ついたち', 2: 'ふつか', 3: 'みっか', 4: 'よっか', 5: 'いつか', 6: 'むいか', 7: 'なのか', 8: 'ようか',
            9: 'ここのか', 10: 'とおか', 14: 'じゅうよっか', 17: 'じゅうしちにち', 19: 'じゅうくにち', 20: 'はつか', 24: 'にじゅうよっか'}
    months = {4: 'しがつ', 7: 'しちがつ', 9: 'くがつ'}
    text = re.sub(r'(?<!\d)(1[0-2]|[1-9])月(?:(3[01]|[12]\d|[1-9])日)?',
                  lambda m: months.get(int(m[1]), integer_kana(m[1]) + 'がつ')
                  + (days.get(int(m[2]), integer_kana(m[2]) + 'にち') if m[2] else ''), text)

    def speak(match):
        number = match[0].replace(',', '').replace('，', '').replace('．', '.')
        whole, dot, fraction = number.partition('.')
        return integer_kana(whole) + ('てん' + ''.join(DIGIT_KANA[int(d)] for d in fraction) if dot else '')

    return NUMBER.sub(speak, text)
