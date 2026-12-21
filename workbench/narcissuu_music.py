"""Conditional track frequencies shared by the blind compiler and leave-one-film-out evaluation."""
from collections import Counter
from functools import lru_cache
import re

from core import ROOT, read_json


def mood_of(text, fallback='daily'):
    for mood, pattern in (
        ('sad', '寂寞|舍不得|难过|对不起|抱歉|别走|孤独|悲伤|泣|失恋|笑不出来'),
        ('relief', '放心|原谅|没事|太好了|安心|よかった'),
        ('warm', '幸福|喜欢|温柔|祝福|恭喜|谢谢|幸せ|ありがとう'),
        ('comic', '乌龙|搞笑|混乱|竟然|怎么会|まさか|[！？!?]{2,}'),
        ('cute', '可爱|撒娇|可愛い'),
    ):
        if re.search(pattern, text):
            return mood
    return fallback


def position(at, seconds):
    fraction = at / max(seconds, 1)
    return 'opening' if fraction < .15 else 'closing' if fraction >= .85 else 'middle'


def contexts(fmt, phase, mood):
    return ('all', fmt, f'{fmt}/{phase}', f'{fmt}/{mood}', f'{fmt}/{phase}/{mood}')


def fit(samples):
    counts = {}
    for fmt, phase, mood, track in samples:
        for key in contexts(fmt, phase, mood):
            counts.setdefault(key, Counter())[track] += 1
    return counts


def probabilities(counts, fmt, phase, mood):
    # Shrink sparse context cells toward the broader observed frequencies.
    scores = Counter()
    for key in contexts(fmt, phase, mood):
        cell = counts.get(key, {})
        if cell:
            total = sum(cell.values())
            prior = 5 if scores else 0
            scores = Counter({t: (cell.get(t, 0) + prior * scores[t]) / (total + prior)
                              for t in scores.keys() | cell.keys()})
    return scores


@lru_cache(maxsize=1)
def training_counts():
    return read_json(ROOT.parent / 'assets/presets/narcissuu-music.json')['counts']

