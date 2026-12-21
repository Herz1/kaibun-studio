"""Recognize script speakers and resolve an explicit or automatic idol voice."""
from __future__ import annotations
import re
import unicodedata
from core import characters, LIBRARY, read_json


def extra_voices():
    return read_json(LIBRARY / 'public_voices.json', [])

CHINESE_SHORT = {
    'mano': '真乃', 'hiori': '灯织', 'meguru': '巡', 'kogane': '恋钟',
    'mamimi': '摩美美', 'sakuya': '咲耶', 'yuika': '结华', 'kiriko': '雾子',
    'toru': '透', 'madoka': '圆香', 'koito': '小糸', 'hinana': '雏菜',
    'nichika': '日花', 'mikoto': '美琴', 'asahi': '朝日', 'fuyuko': '冬优子',
    'mei': '爱依', 'kaho': '果穗', 'chiyoko': '智代子', 'juri': '树里',
    'rinze': '凛世', 'natsuha': '夏叶', 'amana': '甘奈', 'tenka': '甜花',
    'chiyuki': '千雪', 'luca': '路加', 'hana': '羽那', 'haruki': '阳希', 'hazuki': '叶月',
}


def normalize_name(value):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(value or ''))).casefold()


def resolve_speaker(value):
    from kbs.rules import casting
    aliases = {}
    for c in characters():
        for name in [c['id'], c['name'], c['nameZh'], c['short'], CHINESE_SHORT.get(c['id'], c['short']), *c['speakers']]:
            aliases[normalize_name(name)] = c['id']
    for name in ('producer', '制作人', '製作人', 'プロデューサー', 'P'):
        aliases[normalize_name(name)] = 'producer'
    for name in ('narrator', '旁白', 'ナレーション'):
        aliases[normalize_name(name)] = 'narrator'
    for name in ('天井努', '天井努（社长）', '天井努(社长)', '社长', '社長', 'president'):
        aliases[normalize_name(name)] = 'president'
    for identity, names in {'believer': ('信徒', '信徒小姐', '过激粉丝', 'believer'),
                            'nurse': ('护士', '看護師', 'nurse'),
                            'anchor': ('电视主播', '主播', 'アナウンサー', 'anchor'),
                            'judge_owl': ('霍霍判官', 'ホーホ判事', 'judge_owl'),
                            'robin': ('罗宾', 'ロビン', 'robin'),
                            'mob_male': ('路人男', '男路人', '男子路人', '路人甲', 'mob_male'),
                            'mob_female': ('路人女', '女路人', '女子路人', '路人乙', 'mob_female'),
                            'staff_male': ('男工作人员', '工作人员男', '工作人员', '导播', '摄影师', '场务', 'staff_male'),
                            'staff_female': ('女工作人员', '工作人员女', '化妆师', '助理', '女助理', 'staff_female'),
                            'reporter': ('记者', '采访记者', '女记者', '娱乐记者', 'reporter'),
                            'fan_male': ('男粉丝', '粉丝男', '男观众', '观众男', 'fan_male'),
                            'fan_female': ('女粉丝', '粉丝女', '女观众', '观众女', 'fan_female'),
                            'shopkeeper': ('店主', '老板', '店员', '咖啡店老板', 'shopkeeper')}.items():
        for name in names: aliases[normalize_name(name)] = identity
    for v in extra_voices():  # 2026-11-22：public_voices.json 里登记的公共音色 ID（如 narrator_fuyu）也是合法说话人/音色
        aliases.setdefault(normalize_name(v['id']), v['id'])
    for role in casting.SETTINGS['roles']:
        aliases.setdefault(normalize_name(role),role)
    for name,role in casting.SETTINGS['aliases'].items():
        aliases.setdefault(normalize_name(name),role)
    aliases.update({normalize_name('八宫缭'): 'meguru', normalize_name('郁田春希'): 'haruki', normalize_name('春希'): 'haruki'})
    return aliases.get(normalize_name(value))


def resolve_voice(line, default_voice=None):
    """Per-line override > known speaker > default for narrator/producer/unlabelled text."""
    known = {c['id']: c for c in [*characters(), *extra_voices()]}
    explicit = line.get('voiceCharacter')
    if explicit:
        identity = resolve_speaker(explicit)
        if identity not in known:
            raise ValueError('手动音色请选择一位偶像或叶月')
        return known[identity], 'manual'
    speaker = resolve_speaker(line.get('speaker') or 'narrator')
    if speaker in known:
        return known[speaker], 'speaker'
    if speaker is None:
        raise ValueError('无法识别说话人，请在台本中注明角色，或手动指定本句音色')
    if default_voice:
        identity = resolve_speaker(default_voice)
        if identity in known:
            return known[identity], 'default'
        raise ValueError('默认音色请选择一位偶像或叶月')
    raise ValueError('本句没有可自动匹配的偶像音色，请选择“本句音色”或“无说话人默认音色”')
