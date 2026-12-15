"""Chinese-first pagination aligned to retained Japanese word timing."""
from difflib import SequenceMatcher
from functools import lru_cache
from itertools import accumulate
import logging
import re
import unicodedata

import jieba
from pykakasi import kakasi

from speech_readings import comparison_numbers, normalize_reading


VERSION = "caption-v9"
PAGE_LIMIT = 18
MERGE_LIMIT = 22
MIN_DISPLAY = 0.8
MAX_DELAY = 0.3
SPEECH_GAP = 0.18
OPEN = "「『“‘（《〈【("
CLOSE = "」』”’）》〉】)"
PUNCT = "，。！？；：…—、,.!?;:⋯"
NO_BREAK_BEFORE = "的得了着过们吧呢吗啊人个里内"
WEAK_ENDINGS = "把被和与让给从对往害在我你他她是会要能可没绝不就还都也到才再又很更最"
GOOD_STARTS = ("把", "被", "让", "给", "从", "对", "往", "跟", "和", "与", "在", "就", "都", "也", "还", "才", "再", "又",
               "只", "可", "但", "而", "却", "所以", "因为", "如果", "虽然", "不过", "然后", "居然", "竟然", "明明", "其实")
PROTECTED = re.compile(
    r"Life\s*&\s*Style|Terrace\s+Park|《[^》]{1,16}》|“[^”]{1,16}”"
    r"|(?:[０-９0-9]+(?:[.．][０-９0-9]+)?|第?[零一二两三四五六七八九十百千万]+)"
    r"\s*[年月日天时分秒次回个名位人张本台岁点杯场遍公里円]"
    r"|[A-Za-zＡ-Ｚａ-ｚ0-9０-９]+(?:[&'’.-][A-Za-zＡ-Ｚａ-ｚ0-9０-９]+)*|[ァ-ヺー]+"
)
SPOKEN = re.compile(r"[^\w]", re.UNICODE)
MORA = re.compile(r"[ぁ-ゖー]")
SMALL_KANA = set("ゃゅょぁぃぅぇぉゎ")
READER = kakasi()


def _clauses(text):
    """Separate punctuation-delimited clauses, keeping inline quotations intact."""
    start = 0
    has_content = False
    previous = ""
    for index, char in enumerate(text):
        if char.isspace():
            continue
        # ASCII punctuation inside a number or word (2.5, vol.2).
        internal = (previous in ".:" and index > 1 and text[index - 1] == previous
                    and text[index - 2].isascii() and text[index - 2].isalnum()
                    and char.isascii() and char.isalnum())
        boundary = (previous in PUNCT and char not in PUNCT + CLOSE and not internal
                    or previous in "」』" and char in "「『")
        if has_content and boundary:
            yield text[start:index]
            start = index
            has_content = False
        if char not in PUNCT + OPEN + CLOSE:
            has_content = True
        previous = char
    if start < len(text):
        yield text[start:]


@lru_cache(maxsize=1)
def _tokenizer():
    jieba.setLogLevel(logging.WARNING)
    tokenizer = jieba.Tokenizer()
    for word in ("制作人先生", "制作人大人", "事务所", "制作人", "深呼吸", "两人", "两个人",
                 "看见的", "就是", "知不知道", "轻飘飘", "八卦周刊", "狼狈模样", "杂志特辑",
                 "拍摄记录员", "十一点半", "站前", "事前考察", "已经不再", "自己现在", "ルカ"):
        tokenizer.add_word(word)
    return tokenizer


def _split_long(clause):
    if len(clause) <= MERGE_LIMIT:
        return [clause]
    protected = {i for m in PROTECTED.finditer(clause) for i in range(m.start() + 1, m.end())}
    cuts = [0]
    for _, _, end in _tokenizer().tokenize(clause):
        if end < len(clause) and end not in protected and not clause[end].isspace():
            if (clause[end] not in NO_BREAK_BEFORE + PUNCT + CLOSE
                    and clause[end - 1] not in OPEN + "的得"):
                cuts.append(end)
    cuts.append(len(clause))
    # Minimize oversize pages first, then the number of cuts and unevenness.
    # A short final token group may use the four-character merge allowance.
    best = {0: ((0, 0, 0, 0), None)}
    for index, end in enumerate(cuts[1:], 1):
        choices = []
        for start in reversed(cuts[:index]):
            size = end - start
            overflow = size > MERGE_LIMIT
            soft = max(0, size - PAGE_LIMIT)
            if overflow and start != cuts[index - 1]:
                continue
            score = best[start][0]
            last = clause[:end].rstrip()[-1:]
            preferred = end == len(clause) or last in ("，", "、")
            dangling = not preferred and last in WEAK_ENDINGS
            fresh = not preferred and end < len(clause) and clause[end:].startswith(GOOD_STARTS)
            choices.append(((score[0] + (size - MERGE_LIMIT if overflow else 0),
                             score[1] + 1, score[2] + int(not preferred and not fresh),
                             score[3] + (PAGE_LIMIT - min(size, PAGE_LIMIT)) ** 2 // 4 + 25 * soft + 60 * (int(size < 4) + dangling)), start))
        best[end] = min(choices)
    pages, end = [], len(clause)
    while end:
        start = best[end][1]
        pages.append(clause[start:end])
        end = start
    return pages[::-1]


SENTENCE_END = "。！？!?…⋯—"
JOIN_CLAUSES = True  # 关掉则回到逐分句分页（旧行为，测试多页对齐时用）
SENTENCE_PAGE = 14  # N佬 剧情篇 OCR 1,235 页：中位 12 字，63% 收在句末，逗号收尾仅 0.3%


def _join_clauses(pieces):
    """按 N佬 字幕习惯把短分句并回同一页：逗号后尽量不断，句末只在超长时才断。"""
    pages = []
    for piece in pieces:
        if pages:
            prev = pages[-1]
            tail = prev.rstrip()[-1:]
            size = len(prev + piece)
            soft_end = tail in "，、,：:；;"
            if size <= PAGE_LIMIT and (soft_end or size <= SENTENCE_PAGE or tail not in SENTENCE_END):
                pages[-1] = prev + piece
                continue
        pages.append(piece)
    return pages


def chinese_pages(text):
    pages = [page for clause in _clauses(text) for page in _split_long(clause)]
    if JOIN_CLAUSES:
        pages = _join_clauses(pages)
    if len(pages) > 1 and len(pages[-1].strip()) < 4 and len(pages[-2] + pages[-1]) <= MERGE_LIMIT:
        pages[-2:] = ["".join(pages[-2:])]
    return pages


def _normalized(text):
    return SPOKEN.sub("", unicodedata.normalize("NFKC", text))


@lru_cache(maxsize=8192)
def _mora_count(text):
    text = comparison_numbers(normalize_reading(text, extended=True))
    reading = "".join(part["hira"] for part in READER.convert(text))
    return sum(char not in SMALL_KANA for char in MORA.findall(reading)) or len(_normalized(text))


def _script_breaks(script, heard):
    """Transfer script punctuation missing in the ASR text to timed word boundaries."""
    offsets = set()
    at = 0
    for char in script:
        if char in PUNCT:
            offsets.add(at)
        at += len(_normalized(char))
    mapping = {}
    for a, b, size in SequenceMatcher(None, _normalized(script), heard, autojunk=False).get_matching_blocks():
        for i in range(size + 1):
            if a + i in offsets:
                mapping[a + i] = b + i
    return set(mapping.values())


def _paired_anchors(script, pages, words):
    """Prefer literal script punctuation when both languages have parallel clauses."""
    clauses = list(_clauses(script))
    if len(clauses) != len(pages) or not all(_normalized(part) for part in clauses):
        return None
    if any(page.rstrip().rstrip(CLOSE).rstrip()[-1:] not in PUNCT for page in pages[:-1]):
        return None
    source = _normalized(script)
    tokens = [_normalized(word[0]) for word in words]
    heard = "".join(tokens)
    matcher = SequenceMatcher(None, source, heard, autojunk=False)
    if matcher.ratio() < .75:
        return None
    mapping = {a + i: b + i for a, b, size in matcher.get_matching_blocks() for i in range(size)}
    word_indices = {offset: i for i, offset in enumerate(accumulate(map(len, tokens), initial=0))}
    anchors = [0]
    for offset in accumulate(len(_normalized(part)) for part in clauses[:-1]):
        heard_offset = mapping.get(offset)
        if heard_offset == 0 and len(anchors) == 1:
            # An untranscribed opening interjection: let the display pass merge
            # it with the page whose words actually start the recording.
            anchors.append(0)
            continue
        previous = mapping.get(offset - 1)
        if heard_offset in word_indices and previous is not None and 1 <= heard_offset - previous <= 2:
            anchors.append(word_indices[heard_offset])
        elif previous is not None and previous-1 == mapping.get(offset-2) and previous+1 in word_indices:
            # The end of this clause is heard, but the next phrase begins
            # with an ASR insertion, alternate spelling, or name reading.
            anchors.append(word_indices[previous+1])
        else:
            anchors.append(None)
    return anchors


def _speech_words(line, end):
    words, block_starts = [], set()
    segments = line.get("speechSegments") or []
    has_segment_words = any(segment.get("timingWords") for segment in segments)
    if not has_segment_words and (line.get("timingWords") or line.get("wordTimes")):
        segments = [{"text": line.get("text", ""),
                     "timingWords": line.get("timingWords") or line["wordTimes"]}]
    for segment in segments:
        offset = float(segment.get("start", 0))
        timed = []
        for word in segment.get("timingWords") or []:
            text = word.get("text") or word.get("word") or ""
            start = max(0, offset + float(word["start"]))
            stop = min(end, offset + float(word["end"]))
            if text and start < stop:
                timed.append((text, start, stop))
        if not timed:
            continue
        script_breaks = _script_breaks(segment.get("text", ""), "".join(_normalized(w[0]) for w in timed))
        at = 0
        for text, start, stop in timed:
            if _normalized(text):
                if (not words or at in script_breaks or
                        words[-1][0].rstrip().rstrip(CLOSE).endswith(tuple(PUNCT)) or
                        start - words[-1][2] >= SPEECH_GAP - 1e-8):
                    block_starts.add(len(words))
                words.append((text, start, stop))
            elif words:
                previous, left, right = words[-1]
                words[-1] = (previous + text, left, right)
            at += len(_normalized(text))
    return words, sorted(block_starts)


def _align(pages, words, block_starts):
    if len(pages) == 1:
        return [0]
    if len(pages) == len(block_starts):
        return block_starts
    # The forced time-zero page and the first observed word can be distinct
    # anchors when the opening speech was not transcribed.
    starts = {0: -1}
    for index, (_, time, _) in enumerate(words):
        if 0 < time and time not in starts:
            starts[time] = index
    available = sorted(starts.values())
    blocks = set(block_starts)
    # The first spoken word belongs to page one even when the WAV has lead-in.
    available = [index for index in available if index != 0]
    preferred = [index for index in available if index == -1 or index in blocks]
    candidates = preferred if len(preferred) >= len(pages) else available

    # Count readings in context (e.g. 仕事), with word-level counts only
    # interpolating positions inside a speech block.
    positions = [0.0] * len(words)
    total = 0
    for first, last in zip(block_starts, block_starts[1:] + [len(words)]):
        texts = [word[0] for word in words[first:last]]
        mora = _mora_count("".join(texts))
        weights = [max(1, _mora_count(text)) for text in texts]
        subtotal = sum(weights)
        accumulated = 0
        for index, weight in enumerate(weights, first):
            positions[index] = total + mora * accumulated / subtotal
            accumulated += weight
        total += mora

    # Prefix minima implement monotone DP. If there are fewer distinct
    # word starts than pages, reuse anchors and leave short-page handling
    # to the display pass.
    allow_reuse = len(candidates) < len(pages)
    previous = {-1: 0.0}
    predecessors = []
    consumed = 0
    total_zh = sum(len(page) for page in pages)
    for page in pages[:-1]:
        consumed += len(page)
        target = consumed / total_zh
        next_states, parents = {}, {}
        best_score, best_index = float("inf"), None
        for i, index in enumerate(candidates):
            j = i if allow_reuse else i - 1
            if j >= 0:
                candidate = candidates[j]
                score = previous.get(candidate, float("inf"))
                if score < best_score:
                    best_score, best_index = score, candidate
            if best_index is not None:
                position = positions[index] if index >= 0 else 0.0
                distance = (target - position / total) ** 2
                next_states[index] = best_score + distance - (0.004 if index in blocks else 0)
                parents[index] = best_index
        previous = next_states
        predecessors.append(parents)
    anchors = [min(previous, key=previous.get)]
    for parents in reversed(predecessors):
        anchors.append(parents[anchors[-1]])
    return anchors[::-1]


def _merge_short_pages(cues, end):
    index = 0
    while index < len(cues):
        cue = cues[index]
        stop = cues[index + 1]["start"] if index + 1 < len(cues) else end
        if stop - cue["start"] < MIN_DISPLAY - 1e-8:
            neighbors = [i for i in (index - 1, index + 1) if 0 <= i < len(cues)
                         and len(cue["text"] + cues[i]["text"]) <= MERGE_LIMIT]
            if neighbors:
                # Keep a semantic punctuation boundary if the other side is a word split.
                other = min(neighbors, key=lambda i: (
                    cues[min(i, index)]["text"].rstrip()[-1:] in PUNCT + CLOSE,
                    len(cues[i]["text"]), -i))
                left = min(index, other)
                for field in ("text", "sourceJapanese"):
                    cues[left][field] += cues[left + 1][field]
                del cues[left + 1]
                index = max(0, left - 1)
                continue
        index += 1


def _keep_readable(cues, end):
    _merge_short_pages(cues, end)
    # Leave at least a millisecond for later pages when the input has
    # coincident anchors. Work backwards to reserve room before shifting.
    latest = end
    spacing = min(.001, MAX_DELAY / (len(cues) + 1), end / (len(cues) + 1))
    limits = []
    for cue in reversed(cues):
        latest = min(latest - spacing, cue["proposedStart"] + MAX_DELAY)
        limits.append(latest)
    for index, (cue, limit) in enumerate(zip(cues, reversed(limits))):
        if index:
            previous = cues[index - 1]["start"]
            # Preserve chronological order even for a sparse or reordered ASR result.
            cue["start"] = min(limit, max(previous + spacing, cue["start"], previous + MIN_DISPLAY))
    for i, cue in enumerate(cues):
        cue["start"] = round(cue["start"], 4)
        cue["end"] = round(cues[i + 1]["start"], 4) if i + 1 < len(cues) else end


def _proportional_starts(pages, end):
    weights = [max(1, len(_normalized(page))) for page in pages]
    total = sum(weights)
    return [round(end * count / total, 4) for count in accumulate(weights[:-1], initial=0)]


def caption_plan(line, *, pages=None, voiceless=False):
    """Return cues and v8-shaped alignment metadata for an unchanged line."""
    end = float(line.get("duration") or line.get("audioDuration") or 0)
    if pages is None:
        pages = chinese_pages(line.get("translation") or (line.get("text") if voiceless else "") or "")
    old_review = (line.get("captionAlignment") or {}).get("review") or {}
    audio_end = min(end, float(line.get("audioDuration") or end))
    words, blocks = ([], set()) if voiceless else _speech_words(line, audio_end)
    if pages and words:
        anchors = _align(pages, words, blocks)
        paired = _paired_anchors(line.get("text", ""), pages, words)
        if paired:
            aligned = [hint if hint is not None and hint < len(words) else fallback
                       for hint, fallback in zip(paired, anchors)]
            if aligned == sorted(aligned):
                anchors = aligned
        starts = [0.0] + [words[i][1] if i >= 0 else 0.0 for i in anchors[1:]]
        speech = ["".join(w[0] for w in words[max(0, a):max(0, b)])
                  for a, b in zip(anchors, anchors[1:] + [len(words)])]
    elif pages and voiceless:
        starts = _proportional_starts(pages, end)
        speech = [line.get("text", "")] + [""] * (len(pages) - 1)
    elif pages:
        audio = min(end, float(line.get("audioDuration") or end))
        starts = [audio * i / len(pages) for i in range(len(pages))]
        speech = [line.get("text", "")] + [""] * (len(pages) - 1)
    else:
        starts, speech = [], []
    cues = [{"start": start, "end": end, "text": page, "sourceJapanese": ja, "proposedStart": round(start, 4)}
            for start, page, ja in zip(starts, pages, speech)]
    if voiceless:
        if cues:
            _merge_short_pages(cues, end)
            starts = _proportional_starts([cue['text'] for cue in cues], end)
            for cue, start, stop in zip(cues, starts, [*starts[1:], end]):
                cue.update(start=start, end=stop, proposedStart=start)
    else:
        _keep_readable(cues, end)
    minimum = min((c["end"] - c["start"] for c in cues), default=0)
    review = {
        "version": VERSION,
        "retimedFor": old_review.get("retimedFor"),
        "minimumDisplaySeconds": round(minimum, 4),
        "maxReadingCharactersPerSecond": round(max(
            (len(_normalized(c["text"])) / max(.01, c["end"] - c["start"]) for c in cues), default=0), 3),
        "timingAdjustedPages": sum(c["start"] - c["proposedStart"] > .08 for c in cues),
        "insufficientReadTime": bool(cues) and minimum < MIN_DISPLAY - 1e-4,
        "timingSource": "readingDuration" if voiceless else "timingWords" if words else "audioDuration",
        "method": ("Chinese pages apportioned by readable characters" if voiceless else
                   "Chinese punctuation and word boundaries → monotone mora alignment to Japanese word times"),
    }
    return cues, {"version": VERSION, "units": [{"zh": c["text"], "ja": c["sourceJapanese"]} for c in cues],
                  "review": review}
