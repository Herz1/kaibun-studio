"""N 佬（Narcissuu）对标记分卡：从工程 JSON 直接量出节奏、构图、声音指标，对照实测目标。

目标区间见仓库 workflow 手册（剧情篇 story / 28 人合集 ensemble28）。
只读工程，不改任何文件。动作指标要 node（director_plan.mjs）；语速要 pykakasi（用 irodori venv 跑最全）。

    python -B nscore.py <project> [--format story|ensemble28] [--json]
    python -B nscore.py --script <台本.md|.kbs.txt>      # 配音前量台本四项，并列出最长的句子
    python -B gws.py score <project>
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import unicodedata

import core

# (下限, 上限, 说明, 依据)。None 表示该侧不设限。
TARGETS = {
    "story": {
        "zhCharsMedian": (6, 12, "中文字幕每句去标点字数中位", "N1b §3.1：中位 8–10"),
        "ellipsisShare": (.45, .70, "含「……」的字幕占比", "N1b §3.2：55–67%"),
        "silentShare": (.03, .09, "独立「……」沉默行占比", "N1b §3.1：4.5–8.4%"),
        "alternation": (.55, .85, "单句交替率（换人/相邻两句）", "N1b §3.1：58–83%"),
        "pauseMedian": (.85, 1.2, "句间停顿中位（秒）", "N3 §5.1：0.90–1.14"),
        "moraRate": (4.2, 5.3, "句内语速中位（mora/s）", "参考片 4.62（reference_voice_analysis 同口径）"),
        "breathMora": (10, 16, "一口气中位（mora）", "N1b：11–15"),
        "bgmChangesPerMin": (.6, .9, "换曲次数/分", "N3：0.65–0.85"),
        "bgmStopShare": (.6, 1.0, "换曲前有停乐的占比", "N3：65–97%"),
        "bgmSegmentMedian": (55, 110, "单曲连续时长中位（秒）", "N3：65–95 s"),
        "sfxPerMin": (.4, 1.6, "音效次数/分", "N3 §4：0.5–1.5"),
        "cgCount": (1, 4, "正片全屏 CG 张数（不含封面/告示/ED）", "N2b §5：1–4 张"),
        "solo": (.6, .8, "同屏 1 人时长占比", "N2b §2：70.9%"),
        "duo": (.12, .22, "同屏 2 人时长占比", "N2b §2：16.9%"),
        "trio": (.04, .12, "同屏 3 人时长占比", "N2b §2：7.9%"),
        "waist": (.6, .8, "腰上景别占比", "N2b §2：65–75%"),
        "bgChangesPerMin": (.1, .4, "换背景次数/分", "N2b §4：0.15–0.35"),
        "bodyPerMinute": (8.0, 10.5, "身体动作次数/分", "N2b §3：8.27"),
        "captionAligned": (.55, .70, "动作随字幕换页占比", "N2b §3：58–65%"),
        "captionsPerMinute": (9.5, 13.5, "字幕换页/分", "SUMMARY：9.61"),
    },
    "ensemble28": {
        "zhCharsMedian": (7, 13, "中文字幕每句去标点字数中位", "N1a §3.1：中位 10"),
        "ellipsisShare": (.6, .85, "含「……」的字幕占比", "N1a §3.2：78%"),
        "pauseMedian": (.8, 1.0, "句间停顿中位（秒）", "N3 §5.1：0.85–0.96"),
        "moraRate": (3.4, 4.9, "句内语速中位（mora/s）", "N3：3.4–4.85"),
        "breathMora": (12, 20, "一口气中位（mora）", "N1a：12–20"),
        "bgmChangesPerMin": (.5, .8, "换曲次数/分", "N3：0.55–0.75"),
        "sfxPerMin": (0, .15, "音效次数/分", "N3 §4：0–0.1"),
        "cgCount": (0, 0, "正片全屏 CG 张数", "N2a §5：0"),
        "solo": (.98, 1.0, "同屏 1 人时长占比", "N2a §2：100%"),
        "waist": (.95, 1.0, "腰上景别占比", "N2a §2：≥98%"),
        "bodyPerMinute": (10.0, 13.0, "身体动作次数/分", "N2a §3：11.32"),
        "captionAligned": (.62, .70, "动作随字幕换页占比", "N2a §3：65.6%"),
        "captionsPerMinute": (10, 14, "字幕换页/分", "SUMMARY：10.25"),
    },
}
# 设置项：值不对直接列出（不进分数区间）。
SETTINGS = {
    "story": [("dimInactiveActors", False, "N2b §2：全员等亮，不压暗非说话人"),
              ("dialogueStyle.showSpeakerBadge", False, "§8：无头像、无名牌")],
    "ensemble28": [("dimInactiveActors", False, "N2a §2：全员等亮"),
                   ("dialogueStyle.showSpeakerBadge", False, "§8：无头像、无名牌")],
}
SHARES = {"ellipsisShare", "silentShare", "alternation", "bgmStopShare", "solo", "duo", "trio", "waist", "captionAligned"}
PUNCT = re.compile(r"[\s　-〿＀-／：-＠［-｀｛-･…—―\-~～・·「」『』（）()\"'“”‘’!?！？。、，,.：:；;]")
SMALL = set("ゃゅょぁぃぅぇぉゎャュョァィゥェォヮ")
_KKS = None


def _get(project, dotted):
    value = project
    for key in dotted.split("."):
        value = value.get(key) if isinstance(value, dict) else None
    return value


def zh_chars(text):
    return sum(1 for ch in PUNCT.sub("", text or "") if not unicodedata.category(ch).startswith("P"))


def is_silent(line):
    return bool(line.get("silentLine")) or (line.get("text") and not PUNCT.sub("", line["text"]))


def mora(text):
    """平假名化后数拍：拗音小字不计，促音/长音/拨音各一拍。没有 pykakasi 返回 None。"""
    global _KKS
    if _KKS is None:
        try:
            import pykakasi
            _KKS = pykakasi.kakasi()
        except ImportError:
            _KKS = False
    if not _KKS:
        return None
    kana = "".join(item["hira"] for item in _KKS.convert(PUNCT.sub("", text or "")))
    return sum(1 for ch in kana if ("ぁ" <= ch <= "ゟ" or ch == "ー") and ch not in SMALL)


def _speech_span(line):
    words = line.get("wordTimes") or []
    if len(words) >= 2:
        return max(0.0, float(words[-1]["end"]) - float(words[0]["start"]))
    return float(line.get("audioDuration") or 0)


def _q(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, int(round(q * (len(values) - 1))))] if values else None


def _excluded(line):
    """封面、告示牌、举牌说明等非剧情句不计入台词指标。"""
    return bool(line.get("coverCard")) or str(line.get("id", "")).startswith(("op-", "ed-"))


def measure(project, *, motion=True):
    entries, total = core.timeline(project)
    minutes = total / 60 if total else 0
    lines = [e for e in entries if not _excluded(e["data"])]
    spoken = [e for e in lines if not is_silent(e["data"]) and (e["data"].get("text") or "").strip()]
    m = {"seconds": round(total, 1), "lines": len(lines)}

    zh = [zh_chars(e["data"].get("translation") or e["data"].get("text")) for e in spoken]
    m["zhCharsMedian"] = statistics.median(zh) if zh else None
    m["zhCharsP90"] = _q(zh, .9)
    # N1 的 55–67% 量的是中文字幕；盲复刻工程上中文 59% / 日文 18%，所以按字幕算。
    m["ellipsisShare"] = (sum("…" in (e["data"].get("translation") or e["data"]["text"]) for e in spoken) / len(spoken)
                          if spoken else None)
    m["silentShare"] = sum(1 for e in lines if is_silent(e["data"])) / len(lines) if lines else None

    alt, pairs = 0, 0
    for prev, cur in zip(spoken, spoken[1:]):
        if prev["scene"] != cur["scene"]:
            continue
        pairs += 1
        alt += prev["data"].get("speaker") != cur["data"].get("speaker")
    m["alternation"] = alt / pairs if pairs else None

    pauses = []
    for prev, cur in zip(lines, lines[1:]):
        if prev["scene"] == cur["scene"]:
            a, b = prev["data"], cur["data"]
            tail = float(a.get("duration", 0)) - _speech_span(a) - float(a.get("preGap", 0)) if a.get("audioDuration") else float(a.get("postGap", 0))
            pauses.append(max(0.0, min(6.0, max(float(a.get("postGap", 0)), tail) + float(b.get("preGap", 0)))))
    m["pauseMedian"] = statistics.median(pauses) if pauses else None
    m["pauseP90"] = _q(pauses, .9)

    rates, breaths = [], []
    for e in spoken:
        text = e["data"].get("text", "")
        n = mora(text)
        if n is None:
            break
        span = _speech_span(e["data"])
        if n >= 4 and span > .4:
            rates.append(n / span)
        breaths += [b for b in (mora(part) for part in re.split(r"[。！？!?…—、，,]+", text)) if b and b >= 3]
    m["moraRate"] = round(statistics.median(rates), 2) if rates else None
    m["breathMora"] = statistics.median(breaths) if breaths else None

    # BGM：music_events 给出绝对时间；url 为空即停乐。
    from music import music_events
    events = music_events(project)
    changes, stopped, starts, current, stop_seen = 0, 0, [], None, False
    for ev in events:
        url = ev.get("url") or ""
        if not url or ev.get("volume", 1) <= 0:
            stop_seen = True
            continue
        if url != current:
            if current is not None:
                changes += 1
                stopped += stop_seen
            starts.append(ev["start"])
            current = url
        stop_seen = False
    segs = [b - a for a, b in zip(starts, starts[1:] + [total])]
    m["bgmChangesPerMin"] = changes / minutes if minutes else None
    m["bgmStopShare"] = stopped / changes if changes else None
    m["bgmSegmentMedian"] = statistics.median(segs) if segs else None
    m["bgmTracks"] = len({ev.get("url") for ev in events if ev.get("url")})

    sfx = sum(1 for s in project["scenes"] for c in s.get("soundCues", []) if c.get("url"))
    m["sfxPerMin"] = sfx / minutes if minutes else None
    m["sfxDistinct"] = len({c.get("url") for s in project["scenes"] for c in s.get("soundCues", []) if c.get("url")})

    cgs = {(e["data"].get("cg") or {}).get("url") for e in lines if isinstance(e["data"].get("cg"), dict)}
    cgs |= {(s.get("cg") or {}).get("url") for s in project["scenes"] if isinstance(s.get("cg"), dict)}
    m["cgCount"] = len(cgs - {None, ""})

    weights = {"solo": 0.0, "duo": 0.0, "trio": 0.0, "group": 0.0}
    framing, framed = {}, 0.0
    for e in lines:
        d = e["data"]
        if d.get("cg") or d.get("coverCard"):
            continue
        visible = [c for c in d.get("activeCast") or [] if not c.get("hidden")]
        if not visible:
            continue
        w = e["end"] - e["start"]
        key = {1: "solo", 2: "duo", 3: "trio"}.get(len(visible), "group")
        weights[key] += w
        speaker = next((c for c in visible if c.get("character") == d.get("speaker")), visible[0])
        f = speaker.get("framing") or "waist"
        framing[f] = framing.get(f, 0) + w
        framed += w
    staged = sum(weights.values())
    for key, w in weights.items():
        m[key] = w / staged if staged else None
    m["waist"] = framing.get("waist", 0) / framed if framed else None
    m["framing"] = {k: round(v / framed, 3) for k, v in sorted(framing.items())} if framed else {}

    bgs = [s.get("background") for s in project["scenes"] if s.get("lines")]
    m["bgChangesPerMin"] = sum(1 for a, b in zip(bgs, bgs[1:]) if a != b) / minutes if minutes else None

    if motion:
        try:
            import copy
            import director_tools
            from performance_plugin import caption_cues
            # 新片不存 captionCues（渲染时现算）；按 core.subtitle 的同一口径补上，动作计划才看得到字幕页。
            staged_project = copy.deepcopy(project)
            for scene in staged_project["scenes"]:
                for line in scene["lines"]:
                    source = line.get("translation") or line.get("text") or ""
                    if line.get("captionCues") or line.get("hideDialogue") or not source.strip():
                        continue
                    segs = line.get("speechSegments") or [{"start": 0, "end": float(line.get("audioDuration") or line.get("duration") or 1), "text": line.get("text", "")}]
                    line["captionCues"] = caption_cues(source, segs)
            body = aligned = caps = secs = 0.0
            for plan in director_tools.plans(staged_project):
                met = plan["metrics"]
                body += met["bodyEntries"]
                caps += met["captions"]
                secs += met["seconds"]
                aligned += met["captionAlignedShare"] * met["bodyEntries"]
            if secs:
                m["bodyPerMinute"] = body / secs * 60
                m["captionsPerMinute"] = caps / secs * 60
                m["captionAligned"] = aligned / body if body else None
        except Exception as exc:  # node 不在或计划失败：动作指标留空
            m["motionError"] = str(exc)[:200]
    return m


# 2026-12-14 用户定：新片镜头沿用反重力范例片（说话人 + P 剪影、头像名牌、压暗旁人），不改成 N 佬单人镜头。
# 这几项默认只列出、不计分；--camera narcissuu 时才按 N 佬口径计分。
CAMERA_KEYS = {"solo", "duo", "trio", "waist"}


def score(project, fmt=None, *, motion=True, camera="house"):
    fmt = fmt or project.get("format") or "story"
    m = measure(project, motion=motion)
    rows = []
    for key, (lo, hi, label, source) in TARGETS[fmt].items():
        value = m.get(key)
        if value is None:
            status = "n/a"
        elif (lo is None or value >= lo) and (hi is None or value <= hi):
            status = "ok"
        else:
            status = "low" if lo is not None and value < lo else "high"
        if camera == "house" and key in CAMERA_KEYS and status != "n/a":
            status = "ref"
        rows.append({"key": key, "label": label, "value": value, "target": [lo, hi], "status": status, "source": source})
    settings = ([] if camera == "house" else
                [{"key": k, "value": _get(project, k), "expected": v, "source": s}
                 for k, v, s in SETTINGS[fmt] if _get(project, k) != v and not (v is False and _get(project, k) is None)])
    graded = [r for r in rows if r["status"] not in ("n/a", "ref")]
    return {"project": project.get("id"), "format": fmt, "passed": sum(r["status"] == "ok" for r in graded),
            "graded": len(graded), "rows": rows, "settings": settings, "measures": m}


SCRIPT_KEYS = ("zhCharsMedian", "ellipsisShare", "silentShare", "alternation")
# Bound the name separately. Stage directions can be longer than the dialogue.
_CUE = r"(?:（[^\n|]*）|\([^\n|]*\))?"
_KBS = re.compile(r"^([^\s#=/@>*\-][^：:|（(]{0,24}?" + _CUE + r")[：:](.+?)\s*\|\|\s*(.+)$")
_DRAFT = re.compile(r"^\s*(?:[-*]\s*)?\*\*([^*（(]{1,30}?" + _CUE + r")\*\*\s*[：:]\s*(.+)$")
_QUOTE = re.compile(r"^\s*>\s*(.+)$")
_PRODUCTION_HEADING = re.compile(r"^\s*#{1,6}\s*(?:(?:片尾\s*)?ED\s*(?:选曲|制作|工艺)|制作(?:说明|备注|工艺))", re.I)
_PRODUCTION_LABEL = re.compile(r"^(?:片尾\s*)?(?:ED\s*)?(?:选曲|制作工艺|制作|工艺)(?:说明|备注)?$", re.I)
_SCENE = re.compile(r"^\s*(?:#{2,3}\s|={2,3}\s)")


def parse_script(text):
    """读台本草稿：kbs 轻标记（名（情绪）：日 || 中）或反重力编号稿（**名（情绪）**：日 / > 中）。"""
    rows, scene, pending = [], 0, None
    production = False
    for raw in text.splitlines():
        if _SCENE.match(raw) or _PRODUCTION_HEADING.match(raw):
            production = bool(_PRODUCTION_HEADING.match(raw))
            pending = None
            scene += 1
            continue
        if production:
            continue
        if raw.strip().startswith("//"):
            continue
        m = _KBS.match(raw.strip())
        if m:
            rows.append({"scene": scene, "speaker": re.sub(r"[（(].*", "", m[1]).strip(), "text": m[2].strip(),
                         "translation": m[3].strip()})
            pending = None
            continue
        m = _DRAFT.match(raw)
        if m and _PRODUCTION_LABEL.fullmatch(m[1].strip()):
            pending = None
            continue
        if m and not re.search(r"[【】]|^\d+$", m[1]):
            pending = {"scene": scene, "speaker": re.sub(r"[（(].*", "", m[1]).strip(), "text": m[2].strip(), "translation": ""}
            rows.append(pending)
            continue
        m = _QUOTE.match(raw)
        if m and pending is not None and not pending["translation"]:
            pending["translation"] = m[1].strip()
    return rows


def score_script(path, fmt="story"):
    """配音前的台本四项：字数中位、省略号、沉默行、交替率。"""
    from pathlib import Path
    rows = parse_script(Path(path).read_text(encoding="utf-8-sig"))
    if not rows:
        raise ValueError("没认出台词行：支持 kbs（名：日 || 中）与编号稿（**名**：日 + > 中）")
    spoken = [r for r in rows if PUNCT.sub("", r["text"])]
    zh = [zh_chars(r["translation"] or r["text"]) for r in spoken]
    alt = [a["speaker"] != b["speaker"] for a, b in zip(spoken, spoken[1:]) if a["scene"] == b["scene"]]
    m = {"seconds": 0, "lines": len(rows), "zhCharsMedian": statistics.median(zh) if zh else None,
         "zhCharsP90": _q(zh, .9),
         "ellipsisShare": sum("…" in (r["translation"] or r["text"]) for r in spoken) / len(spoken) if spoken else None,
         "silentShare": (len(rows) - len(spoken)) / len(rows),
         "alternation": sum(alt) / len(alt) if alt else None}
    rows_out = []
    for key in SCRIPT_KEYS:
        lo, hi, label, source = TARGETS[fmt][key] if key in TARGETS[fmt] else (None, None, key, "")
        if lo is None and hi is None:
            continue
        v = m[key]
        status = "n/a" if v is None else "ok" if lo <= v <= hi else "low" if v < lo else "high"
        rows_out.append({"key": key, "label": label, "value": v, "target": [lo, hi], "status": status, "source": source})
    long = sorted(((zh_chars(r["translation"] or r["text"]), r) for r in spoken), key=lambda x: -x[0])[:8]
    graded = [r for r in rows_out if r["status"] != "n/a"]
    return {"project": str(path), "format": fmt, "passed": sum(r["status"] == "ok" for r in graded), "graded": len(graded),
            "rows": rows_out, "settings": [], "measures": m,
            "longest": [{"chars": n, "speaker": r["speaker"], "translation": r["translation"] or r["text"]} for n, r in long]}


def _fmt(v):
    return "—" if v is None else f"{v:.2f}" if isinstance(v, float) else str(v)


def report_text(result):
    head = (f"{result['measures']['seconds'] / 60:.1f} 分钟 · " if result["measures"]["seconds"] else "台本 · ")
    out = [f"{result['project']} · {result['format']} · 达标 {result['passed']}/{result['graded']} · "
           f"{head}{result['measures']['lines']} 句"]
    mark = {"ok": "  ", "low": "↓ ", "high": "↑ ", "n/a": "· ", "ref": "○ "}
    for r in result["rows"]:
        lo, hi = r["target"]
        pct = r["key"] in SHARES
        rng = (f"{lo:.0%}–{hi:.0%}" if pct else f"{lo:g}–{hi:g}")
        val = (f"{r['value']:.0%}" if pct and r["value"] is not None else
               ("—" if r["value"] is None else f"{r['value']:.2f}" if isinstance(r["value"], float) else str(r["value"])))
        out.append(f"{mark[r['status']]}{r['label']:<22} {val:>8}   目标 {rng:<10} {r['source']}")
    for s in result["settings"]:
        out.append(f"✗ 设置 {s['key']} = {s['value']!r}，应为 {s['expected']!r}（{s['source']}）")
    m = result["measures"]
    if "longest" in result:
        out.append(f"  字数 P90 {m.get('zhCharsP90')} · 最长的几句（先拆这些）：")
        out += [f"    {x['chars']:>3} 字 {x['speaker']}：{x['translation'][:60]}" for x in result["longest"]]
        return "\n".join(out)
    extra = [f"景别 {m.get('framing')}", f"曲目 {m.get('bgmTracks')} 首", f"音效 {m.get('sfxDistinct')} 种",
             f"字数 P90 {m.get('zhCharsP90')}", f"停顿 P90 {_fmt(m.get('pauseP90'))}s"]
    if m.get("motionError"):
        extra.append("动作指标未算：" + m["motionError"])
    out.append("  " + " · ".join(extra))
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("projects", nargs="+", help="工程 id；加 --script 时为台本文件路径")
    ap.add_argument("--script", action="store_true", help="量台本草稿（kbs 或反重力编号稿），配音前用")
    ap.add_argument("--format", choices=sorted(TARGETS))
    ap.add_argument("--no-motion", action="store_true", help="不跑 node 动作计划（快）")
    ap.add_argument("--camera", choices=("house", "narcissuu"), default="house",
                    help="镜头几项是否按 N 佬计分；默认 house（沿用范例片镜头，只列出不计分）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if args.script:
        results = [score_script(path, args.format or "story") for path in args.projects]
    else:
        results = [score(core.read_json(core.PROJECTS / f"{pid}.json"), args.format, motion=not args.no_motion,
                         camera=args.camera)
                   for pid in args.projects]
    if args.json:
        print(json.dumps(results if len(results) > 1 else results[0], ensure_ascii=False, indent=1))
    else:
        print("\n\n".join(report_text(r) for r in results))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
