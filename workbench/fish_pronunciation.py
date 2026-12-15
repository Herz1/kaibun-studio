"""Fish Audio S2.1 Pro (s2.1-pro-free) 角色级发音词典、重音控制与动态参考策略。

经 2026-11-26 实机 API 探针与亲耳盲听验证（对照 N 佬学习集原片与 SC 官方原声）：
1. s2.1-pro-free 原生支持 pronunciation_dictionary（OpenJTalk 音素 + 0/1 高低音核）与内联
   `<|phoneme_start|>...<|phoneme_end|>`，但按字面精确匹配；若上游提前把汉字转为假名，
   仅写汉字键的旧词典会被架空，因此本模块同时注册汉字与假名/片假名双键。
2. 修正旧 readings.toml 中的典型重音误差（如市川雏菜「雛菜」官方与 N 佬均为平板微扬
   `hi0na1na1`，而非头高 `hi1na0na0`），并补齐冬优子/路加/雏菜等高频口头禅音高核。
3. s2.1-pro-free 通过 `Content-Type: application/msgpack` 原生支持 `references` 零样本
   多参考克隆，可按角色/语气挂载干净的本机官方原声或学习集干声，绕过静态音色缺口癖或带喘息的缺陷。
"""
from __future__ import annotations

import re
from pathlib import Path

from core import LIBRARY, SOURCE

# 全员通用：修正与补全高风险人名/称呼 OpenJTalk 音高（同时注册汉字 + 假名键防止被 normalize_reading 架空）
COMMON_PHONEME_OVERRIDES: list[tuple[str, str]] = [
    # 黛冬优子、大崎甘奈：头高 ①（2026-12-07 用户听审定，见 text-library/rules/name-accents.md）
    ('黛冬優子', 'ma0yu1zu0mi0fu1yu0ko0'),
    ('冬優子', 'fu1yu0ko0'),
    ('ふゆこ', 'fu1yu0ko0'),
    ('フユコ', 'fu1yu0ko0'),
    ('甘奈', 'a1ma0na0'),
    ('あまな', 'a1ma0na0'),
    ('アマナ', 'a1ma0na0'),
    # 市川雏菜：平板型 hi0na1na1（修正旧 readings.toml 误标头高 hi1na0na0）
    ('市川雛菜', 'i0chi1ka0wa0hi0na1na1'),
    ('雛菜', 'hi0na1na1'),
    ('ひなな', 'hi0na1na1'),
    ('ヒナナ', 'hi0na1na1'),
    # 斑鸠路加：头高 ① ru1ka0
    ('斑鳩ルカ', 'i0ka1ru1ga0ru1ka0'),
    ('ルカ', 'ru1ka0'),
    ('るか', 'ru1ka0'),
    # 放克五人组及其他易误读人名（兼顾汉字与假名）
    ('樹里', 'ju1ri0'),
    ('じゅり', 'ju1ri0'),
    ('果穂', 'ka1ho0'),
    ('かほ', 'ka1ho0'),
    ('智代子', 'chi1yo0ko0'),
    ('ちよこ', 'chi1yo0ko0'),
    ('凛世', 'ri1N0ze0'),
    ('りんぜ', 'ri1N0ze0'),
    ('夏葉', 'na0tsu1ha0'),
    ('なつは', 'na0tsu1ha0'),
    ('愛依', 'me1i0'),
    ('円香', 'ma1do0ka0'),
    ('まどか', 'ma1do0ka0'),
    ('小糸', 'koi1to0'),
    ('こいと', 'koi1to0'),
    ('摩美々', 'ma0mi1mi0'),
    ('まみみ', 'ma0mi1mi0'),
    ('恋鐘', 'ko0ga1ne0'),
    ('こがね', 'ko0ga1ne0'),
    ('灯織', 'hi0o1ri0'),
    ('ひおり', 'hi0o1ri0'),
    ('真乃', 'ma1no0'),
    ('千雪', 'chi0yu1ki1'),
    ('ちゆき', 'chi0yu1ki1'),
    ('羽那', 'ha0na1'),
    ('美琴', 'mi0ko1to1'),
    ('にちか', 'ni0chi1ka0'),
    ('283プロ', 'tsu0ba1sa1pu0ro0'),
    ('283プロダクション', 'tsu0ba1sa1pu1ro0da0kU0sho0N0'),
]

# 角色专属口头禅与人设重音词典（仅在该角色发言时注入，避免误伤其他角色把「ふゆ」当季节名词）
CHARACTER_PHONEMES: dict[str, list[tuple[str, str]]] = {
    'fuyuko': [
        # 冬优子自称「ふゆ」为明确头高 ①（非季节名词尾高）
        ('ふゆ', 'fu1yu0'),
        ('フユ', 'fu1yu0'),
        ('あんた', 'a1N0ta0'),
        ('アンタ', 'a1N0ta0'),
    ],
    'yuika': [
        # 结华专属昵称「ふゆゆ」中高 ②
        ('ふゆゆ', 'fu0yu1yu0'),
        ('フユユ', 'fu0yu1yu0'),
    ],
    'hinana': [
        # 雏菜口癖：轻快微扬，防叹气/鼻音
        ('やは', 'ya0ha1'),
        ('ヤハ', 'ya0ha1'),
        ('あは', 'a0ha1'),
        ('アハ', 'a0ha1'),
        ('しあわせ', 'shi0a1wa1se0'),
    ],
    'luca': [
        # 路加高频称呼与口癖：干脆头高、防软绵
        ('アンタ', 'a1N0ta0'),
        ('あんた', 'a1N0ta0'),
        ('オメェ', 'o0me1e0'),
        ('テメェ', 'te0me1e0'),
        ('カミサマ', 'ka1mi0sa0ma0'),
        ('神様', 'ka1mi0sa0ma0'),
    ],
    'asahi': [
        ('っす', 'clsu0'),
    ],
    'kogane': [
        ('ばい', 'ba1i0'),
        ('ばってん', 'ba0clte1N0'),
    ],
}

# 角色级最优 Fish S2.1 Pro 采样与文本清洗配置
CHARACTER_SAMPLING: dict[str, dict] = {
    'fuyuko': {'temperature': 0.55, 'top_p': 0.65, 'normalize': True, 'stripEllipsis': True},
    'hinana': {'temperature': 0.55, 'top_p': 0.65, 'normalize': False, 'stripEllipsis': True},
    'luca': {'temperature': 0.50, 'top_p': 0.62, 'normalize': False, 'stripEllipsis': True},
    'mamimi': {'temperature': 0.55, 'top_p': 0.68, 'normalize': False, 'stripEllipsis': True},
    'producer': {'temperature': 0.55, 'top_p': 0.65, 'normalize': True, 'stripEllipsis': True},
}

# 经实听核验的本机干净参考包（用于 s2.1-pro-free msgpack references 零样本克隆）
# 每条为 (相对 studio/library/voices/ 的路径, 精确日语转写)
VERIFIED_ZERO_SHOT_REFS: dict[str, list[tuple[str, str]]] = {}  # 仓库不带参考音频；本机自己填 (相对路径, 转写)

CHARACTER_SAMPLING['producer_v1'] = CHARACTER_SAMPLING['producer']


def build_pronunciation_dictionary(character: str | None = None, base_items: list[dict] | None = None) -> list[dict] | None:
    """合并 eidolon-sc 基础读音表、全员纠错覆盖与当前角色专属口头禅音高字典。"""
    merged: dict[str, str] = {}
    if base_items:
        for item in base_items:
            k = item.get('key')
            v = item.get('value')
            if k and v:
                merged[k] = v
    for k, v in COMMON_PHONEME_OVERRIDES:
        merged[k] = v
    if character and character in CHARACTER_PHONEMES:
        for k, v in CHARACTER_PHONEMES[character]:
            merged[k] = v
    if not merged:
        return None
    # 按键长降序，确保全名优先于简称匹配
    items = [
        {'key': k, 'value': merged[k], 'case_sensitive': True}
        for k in sorted(merged.keys(), key=lambda x: (-len(x), x))
    ]
    return [{'items': items}]


def prepare_fish_text(text: str, character: str | None = None) -> str:
    """面向 Fish S2.1 Pro 的轻度断句与口癖保护预处理（不破坏原台本与内联 phoneme 标签）。"""
    out = str(text or '').strip()
    if not out:
        return out
    if any(ch in out for ch in '()（）'):
        from speech_text import unwrap_parenthesized_dialogue
        out = unwrap_parenthesized_dialogue(out)
        if not out:
            return out
    profile = CHARACTER_SAMPLING.get(character or '', {})
    if profile.get('stripEllipsis'):
        # 句首省略号常触发重喘息/干咳，直接剔除；句中省略号改逗号保留短呼吸停顿
        out = re.sub(r'^[\s…]+', '', out)
        out = re.sub(r'…+[っッ]?(?=[！？!?」』]*$)', '。', out)
        out = re.sub(r'…+', '、', out)
        out = re.sub(r'、{2,}', '、', out).replace('、。', '。').replace('、！', '！').replace('、？', '？')
    if character == 'hinana':
        # 实听 V4b 证实：雏菜「あは〜/やは〜」片假名化可彻底避免叹气与鼻音漂移
        out = re.sub(r'(?<![ぁ-んァ-ン])あは(?=[〜～ー])', 'アハ', out)
        out = re.sub(r'(?<![ぁ-んァ-ン])やは(?=[〜～ー])', 'ヤハ', out)
    return out.strip()


def resolve_zero_shot_references(character: str | None) -> list[dict]:
    """返回指定角色在本机已就绪的零样本参考音频清单 [{path, text}]。"""
    specs = VERIFIED_ZERO_SHOT_REFS.get(character or '', [])
    resolved: list[dict] = []
    for rel, transcript in specs:
        p = LIBRARY / 'voices' / rel
        if p.is_file():
            resolved.append({'path': str(p), 'text': transcript})
    return resolved


def character_tts_profile(character: str | None) -> dict:
    """返回角色推荐采样参数与字典/参考配置。"""
    base = {'temperature': 0.65, 'top_p': 0.75, 'normalize': True, 'stripEllipsis': False}
    if character in CHARACTER_SAMPLING:
        base.update(CHARACTER_SAMPLING[character])
    return base
