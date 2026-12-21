"""Keep source subtitles verbatim, mapping TTS cuts onto the displayed script."""
from copy import deepcopy
from difflib import SequenceMatcher
import re
import string
import review

PUNCT = re.compile(r'[。.!！?？]+|[…]+|[、，,；;：:]+')
CLOSERS = '」』”’）》】"'
GROUP = {"，":"、", ",":"、", "；":"、", ";":"、", "：":"、", ":":"、",
         "…":"……", ".":"。", "！":"！？", "？":"！？", "!":"！？", "?":"！？"}


def mark(text):
    token = text.rstrip(" \t\n"+CLOSERS)[-1:]
    return GROUP.get(token, token if token == "。" else "、")


def stops(text):
    out = []
    for match in PUNCT.finditer(text):
        end = match.end()
        while end < len(text) and text[end] in CLOSERS:
            end += 1
        if text[end:].strip():
            out.append((end, mark(match[0])))
    return out


def chunks(text, cuts):
    return [text[a:b] for a, b in zip([0]+cuts, cuts+[len(text)])]


def japanese(display, parts):
    # TTS substitutes readings (e.g. 283 -> つばさ), ellipses and spaces.
    source = "".join(parts)
    matches = SequenceMatcher(None, source, display, autojunk=False).get_matching_blocks()
    cuts, cursor = [], 0
    for part in parts[:-1]:
        cursor += len(part)
        pos = next((b+cursor-a for a, b, n in matches if a <= cursor <= a+n), None)
        candidates = [i for i, p in stops(display) if p == mark(part) and i > (cuts[-1] if cuts else 0)]
        if pos is None:
            pos = round(cursor*len(display)/len(source))
        if candidates:
            pos = min(candidates, key=lambda v: abs(v-pos))
        if not (cuts[-1] if cuts else 0) < pos < len(display):
            raise ValueError(f"无法对齐日文段落 {display} {parts}")
        cuts.append(pos)
    return chunks(display, cuts)


def chinese(jp, text):
    source = "".join(jp)
    ja, zh = stops(source), stops(text)
    aligned = [k for _, k in ja] == [k for _, k in zh]
    correspond = {a:b for (a, _), (b, _) in zip(ja, zh)}
    cuts, cursor = [], 0
    if len(text) < len(jp):
        raise ValueError(f"译文短于拆段数 {text}")
    for i, part in enumerate(jp[:-1]):
        cursor += len(part)
        low = (cuts[-1] if cuts else 0)+1
        high = len(text)-(len(jp)-1-i)
        if aligned and cursor in correspond:
            cut = correspond[cursor]
        else:
            aligned = False
            target = cursor*len(text)/len(source)
            options = [j for j, _ in zh if low <= j <= high
                       and re.search(r"\w", text[low-1:j]) and re.search(r"\w", text[j:])]
            cut = min(options, key=lambda j: abs(j-target)) if options else min(high, max(low, round(target)))
        cuts.append(cut)
    return chunks(text, cuts), not aligned


def migrate_acting(old, lines, starts, report):
    for cue in old.get("actingCues", []):
        try:
            if "at" in cue:
                at = float(cue["at"])
            elif "word" in cue:
                at = review.word_time(old, cue["word"])
            else:
                at = float(old["captionCues"][cue["cue"]]["start"])
            dest = next(l for l, t in zip(lines, starts) if t <= at < t+l["audioDuration"])
            if dest.get("actingCues"):
                raise ValueError("同一字幕框已有演出")
            dest["captionCues"] = [dict(start=0, end=dest["duration"], text=dest["translation"],
                                        sourceJapanese=dest["text"])]
            dest["actingCues"] = [dict({k:v for k,v in cue.items() if k not in ("at","cue","word")}, cue=0)]
        except (KeyError, IndexError, StopIteration, ValueError, TypeError) as e:
            report["dropped"].append(dict(id=old["id"], cue=cue, reason=str(e) or "不在有效录音区间"))


def redistribute_cg(cg, lines):
    total = sum(l["duration"]+l["preGap"] for l in lines)
    z0, z1 = cg.get("z0", 1.), cg.get("z1", 1.)
    elapsed = 0
    for i, l in enumerate(lines):
        start = elapsed
        elapsed += l["duration"]+l["preGap"]
        item = dict(cg, z0=round(z0+(z1-z0)*start/total, 6), z1=round(z0+(z1-z0)*elapsed/total, 6))
        if i:
            item.pop("fadeIn", None)
        if i+1 < len(lines):
            item.pop("fadeOut", None)
        l["cg"] = item


def expand(project, rec, gaps, report, anchors=None):
    seams = {}
    for scene in project["scenes"]:
        result, migrated = [], {}
        for old in scene["lines"]:
            lid = old["id"]
            parts = rec.parts.get(lid)
            if not parts:
                result.append(old)
                continue
            jp = japanese(old["text"], [p["text"] for p in parts])
            zh, manual = chinese(jp, old["translation"])
            proposed = zh
            if any("translation" in part for part in parts):
                exact = [part.get("translation") for part in parts]
                if not all(isinstance(z, str) and z.strip() for z in exact) or "".join(exact) != old["translation"]:
                    raise ValueError(f"{lid} 分段译文与原稿不一致")
                zh, manual = exact, True
            if lid in (anchors or {}):
                anchor = anchors[lid]
                if len(parts) != 2 or old["translation"].count(anchor) != 1:
                    raise ValueError(f"{lid} 译文切点已失效 {anchor}")
                zh = chunks(old["translation"], [old["translation"].index(anchor)])
                manual = True
            lines, starts = [], []
            for i, part in enumerate(parts):
                line = {k:deepcopy(v) for k,v in old.items() if k not in
                        ("actingCues","captionCues","review","marks","cg","wordTimes","audit","envelope","audioPlayback")}
                line.update(id=lid+"-"+string.ascii_lowercase[i] if len(parts)>1 else lid, text=jp[i], translation=zh[i],
                            preGap=0 if i else old["preGap"],
                            postGap=gaps[mark(part["text"])] if i+1 < len(parts) else old["postGap"])
                start = rec.segment(line, old["audioVoiceCharacter"], part, old, rec.offsets[lid][i])
                starts.append(start)
                if line["audit"].get("passed") is not True:
                    report["qa"].append(dict(id=line["id"], issues=line["audit"].get("issues"),
                                              passed=line["audit"].get("passed")))
                lines.append(line)
            if old.get("cg"):
                redistribute_cg(old["cg"], lines)
            migrate_acting(old, lines, starts, report)
            for a, b in zip(lines, lines[1:]):
                seams[a["id"], b["id"]] = a["postGap"]
            if len(parts) == 1:
                report.setdefault("singletons", []).append(lid)
                result.extend(lines)
                continue
            record = dict(id=lid, proposed=proposed, ids=[l["id"] for l in lines], original=old["translation"], zh=zh, jp=jp,
                          punctuation=[mark(p["text"]) for p in parts[:-1]])
            report["splits"].append(record)
            if manual:
                report["manual"].append(record)
            migrated[lid] = lines
            result.extend(lines)
        for key in ("soundCues", "musicCues", "musicDrops"):
            for cue in scene.get(key, []):
                lines = migrated.get(cue.get("lineId"))
                if lines:
                    cue["lineId"] = lines[-1 if cue.get("anchor") == "speech-end" else 0]["id"]
        scene["lines"] = result
    return seams
