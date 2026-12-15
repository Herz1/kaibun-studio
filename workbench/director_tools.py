"""Offline director packs, catalogue, checks and preview contact sheets.

Planning uses the same JavaScript modules as the renderer. Downloads and rendering
are explicit operations; inspecting a pack never fetches audio or loads ASR.
"""
from __future__ import annotations

import array
import copy
import io
import json
import math
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

import core
import review


class SoundDownloadError(RuntimeError):
    code = "SOUND_DOWNLOAD_EXTERNAL_REQUIRED"
    exit_code = 3


def _scene(project, index):
    if type(index) is not int or not 0 <= index < len(project["scenes"]):
        raise ValueError("场景序号无效（从 0 开始）")
    return project["scenes"][index]


def write_output(name, content):
    path = core.contained(core.ROOT, Path(name).resolve())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _plan_inputs(project, indexes):
    entries, _ = core.timeline(project)
    spans = {s["scene"]: s for s in core.scene_times(project)}
    outfits = core.outfits()
    page_limit = project.get("dialogueStyle", {}).get("pageMaxChars", 30)
    if project.get("performancePlugin", {}).get("retimeV2"):
        from narcissuu_motion_v2 import page_limit as renderer_page_limit
        page_limit = renderer_page_limit(project)
    animations, result = {}, []
    for index in indexes:
        scene = _scene(project, index)
        span = spans.get(index, {"start": 0, "end": 0})
        actors = []
        members = scene.get("cast", [])
        if project.get('stylePreset') == 'narcissuu':
            # The scene cast is the opening shot. Reverse shots can introduce
            # actors whose outfits do not appear in that opening shot.
            members = list({m['character']: m for m in [
                *members, *(m for line in scene['lines'] for m in line.get('activeCast', []))]
                if m.get('type') != 'silhouette' and not m.get('silhouette')}.values())
        for member in members:
            actor = member.get("character", member.get("idol"))
            key = (actor, member.get("outfit"))
            if key not in animations:
                animations[key] = review.actor_animations({'cast':[member]}, actor, outfits)
            actors.append({"id": actor, "flip": bool(member.get("flip")), **animations[key]})
        result.append({"index": index, "id": scene["id"], "name": scene.get("name", scene["id"]),
                       "format": project.get("format"),
                       "start": span["start"], "end": span["end"], "actors": actors,
                       "settings": project.get("performancePlugin", {}),
                       "pageMaxChars": page_limit,
                       "entries": [e for e in entries if e["scene"] == index]})
    return result


def plans(project, indexes=None, *, tune=False):
    indexes = list(range(len(project["scenes"]))) if indexes is None else indexes
    payload = {"scenes": _plan_inputs(project, indexes), "tune": tune}
    try:
        result = subprocess.run(["node", str(core.ROOT / "director_plan.mjs")],
                                input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                                capture_output=True, cwd=core.ROOT, timeout=60,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    except OSError as exc:
        raise RuntimeError("无法运行 Node 动作计划，请安装或检查 node：" + str(exc)) from exc
    if result.returncode:
        raise RuntimeError("Node 动作计划失败：" + result.stderr.decode("utf-8", errors="replace")[-2000:])
    return json.loads(result.stdout.decode("utf-8"))["scenes"]


def plan(project, scene):
    p = review._load(project)
    _scene(p, scene)
    result = {"project": project, **plans(p, [scene])[0]}
    if p.get('stylePreset') == 'narcissuu':
        actions = p['scenes'][scene].get('actionPlan', [])
        result['presetPlan'] = {'actions':len(actions), 'synced':sum(a['synced'] for a in actions),
                                'cuts':max(0,len(p['scenes'][scene].get('shotPlan', []))-1),
                                'format':p['format']}
    return result


def _metric_text(metrics):
    return (f"动作 {metrics['bodyPerMinute']:.2f}/分（目标 8–13）；"
            f"随字幕换页 {metrics['captionAlignedShare']:.1%}（目标 ≥60%）；"
            f"字幕 {metrics['captionsPerMinute']:.2f}/分（目标约 13）；"
            f"{metrics['seconds']:.2f}s / {metrics['bodyEntries']} 次动作 / {metrics['captions']} 页。"
            "这些是共用引擎的确定性计划指标，实际画面需渲染确认。")


def plan_text(value):
    lines = [f"s{value['index']:02} · {value['name']} · 动作计划（表情/视线取每页开始后 0.3s）"]
    for page in value["pages"]:
        lines.append(f"{page['lineId']} p{page['cue']} {page['start']:.2f}–{page['end']:.2f}s "
                     f"{page['speaker']}: body={page['body']} face={page['face']} eye={page['eye']} "
                     f"intent={page['intent']} [{page['reason']}]")
    lines.extend(["指标：" + _metric_text(value["metrics"])])
    if 'presetPlan' in value:
        preset = value['presetPlan']
        lines.append(f"Narcissuu {preset['format']} 分镜表：{preset['actions']} 次动作，其中 {preset['synced']} 次随字幕，"
                     f"{preset['cuts']} 次场内硬切。上行是共用动画规划器的估算，画面以宿主渲染为准。")
    return "\n".join(lines)


def pack(project, scene):
    p = review._load(project)
    raw = _scene(p, scene)
    value = plans(p, [scene])[0]
    rows = [r for r in review.table(project)["lines"] if r["sceneIndex"] == scene]
    one = lambda s: " ".join(str(s or "").split())
    dump = lambda obj: json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    from music import music_events
    active = next((e for e in reversed(music_events(p)) if e["start"] <= value["start"] + .000001), {})
    out = [f"# 导演包 · {project} · s{scene:02} · {one(value['name'])}",
           "场景序号从 0 开始；所有字幕/词时间相对于本句起点。正文只读。",
           "立绘状态 stagingNotes：" + one(raw.get("stagingNotes")),
           "BGM（场初实际，含沿用前场）：" + one(active.get("url") or "无") + f" · volume={active.get('volume', 0)} · " + one(raw.get("musicReason")),
           "音乐提示 musicCues：" + dump(raw.get("musicCues", [])),
           "音效提示 soundCues：" + dump(raw.get("soundCues", [])), "", "## 出场角色与衣装动画"]
    import acting_presets
    for actor in value["actors"]:
        out.extend([f"- {actor['id']} · 衣装 {actor['outfit']}",
                    "  身体：" + ", ".join(actor["body"]), "  表情：" + ", ".join(actor["face"])])
        preset_doc = acting_presets.load_preset(actor["id"])
        if preset_doc and isinstance(preset_doc.get("presets"), dict):
            avail = set(actor.get("all") or []) | set(actor.get("body") or []) | set(actor.get("face") or [])
            groups = []
            for emo in acting_presets.EMOTIONS:
                items = [
                    p for p in preset_doc["presets"].get(emo, [])
                    if not avail or (p.get("body") in avail and p.get("face") in avail)
                ]
                if items:
                    groups.append(emo + ": " + "; ".join(f"{p['id']}({one(p.get('note'))})" for p in items))
            if groups:
                out.append("  演出预设：" + " | ".join(groups))
    out.extend(["", "## 逐句与当前动作计划"])
    for row in rows:
        line = raw["lines"][row["index"]]
        audit = row.get("audit") or {}
        pages = [page for page in value["pages"] if page["lineId"] == row["id"]]
        duration = row["audioDuration"]
        out.extend([f"### {row['n']:03} · {row['id']} · {row['speaker']} ({row['speakerName']})",
                    "日文：" + one(row["text"]), "中文：" + one(row["translation"]),
                    f"voiceStyle={row['voiceStyle']} emotion={row['emotion']} · 录音={duration}s "
                    f"· 语速={audit.get('moraPerSecond')} mora/s · preGap={row['preGap']:.2f}s "
                    f"postGap={row['postGap']:.2f}s · 句内停顿={dump(audit.get('pauses'))}"])
        out.append("字幕页：" + " · ".join(f"p{i} {c['start']:.2f}–{c['end']:.2f} {one(c['text'])}"
                                           for i, c in enumerate(line.get("captionCues", []))))
        out.append("词时间：" + " · ".join(f"{w['start']:.2f} {one(w['word'])}" for w in review.timing_words(line)))
        out.append("动作计划：" + " · ".join(f"p{c['cue']} body={c['body']} face={c['face']} eye={c['eye']} "
                                             f"({c['intent']}/{c['reason']})" for c in pages))
        if line.get("actingCues"):
            out.append("导演覆盖：" + dump(line["actingCues"]))
    out.extend(["", "## 本场指标", _metric_text(value["metrics"]), ""])
    # Normal 28-person scenes are <100 lines; keep unusually large scenes compact.
    if len(out) > 300:
        header = out[:out.index("## 逐句与当前动作计划") + 1]
        body = out[len(header):-4]
        group_size = max(1, math.ceil(len(body) / max(1, 296 - len(header))))
        out = header + [" | ".join(body[i:i + group_size]) for i in range(0, len(body), group_size)] + out[-4:]
    return "\n".join(out)


def _sound_catalog():
    items = {}
    for name in ("music_references.json", "sound_candidates.json", "sounds.json", "imports.json"):
        for source in core.read_json(core.LIBRARY / name, []):
            if source.get("kind") not in {"bgm", "se"}:
                continue
            identity = source["id"]
            previous = items.get(identity, {})
            items[identity] = {**previous, **source, "downloadable": bool(
                previous.get("downloadable") or source.get("downloadUrl") or source.get("bilibili"))}
    bindings = core.read_json(core.LIBRARY / "music_bindings.json", {})
    for identity, source in items.items():
        bound = items.get(bindings.get(identity), {})
        url = source.get("url") or bound.get("url")
        source.update(url=url, name=source.get("name") or source.get("title") or identity,
                      available=review._exists(url), seconds=source.get("seconds", bound.get("seconds")),
                      tags=source.get("tags", []), category=source.get("category", ""))
    return items


def resolve_sound(identity):
    if not isinstance(identity, str):
        raise ValueError("soundId 必须是目录 ID")
    sound = _sound_catalog().get(identity)
    if sound is None:
        raise ValueError("找不到音源 ID：" + identity)
    if not sound["available"]:
        raise ValueError("音源尚未在本机：" + identity + "；请先通过素材库下载")
    return sound


def sounds(kind=None, grep=None, available=False, downloadable=False):
    items = _sound_catalog()
    usages = {}
    cache_path = core.WORK / "review/sound-usage.json"
    cache = core.read_json(cache_path, {})
    updated = {}
    for path in core.PROJECTS.glob("*.json"):
        stamp = [1, review._stamp(path)]
        saved = cache.get(path.stem, {})
        if saved.get("stamp") == stamp:
            references = saved["references"]
        else:
            p = core.read_json(path)
            references = []
            for si, scene in enumerate(p.get("scenes", [])):
                pairs = [(scene.get("bgmId"), scene.get("bgm")), (None, scene.get("se"))]
                pairs += [(c.get("soundId"), c.get("url")) for key in ("musicCues", "soundCues") for c in scene.get(key, [])]
                use = {"project": p["id"], "scene": si, "name": scene.get("name", scene["id"])}
                references.extend({"id": identity, "url": url, "use": use} for identity, url in pairs if identity or url)
            from music import music_events
            events = music_events(p)
            for span in core.scene_times(p):
                scene = p["scenes"][span["scene"]]
                use = {"project": p["id"], "scene": span["scene"], "name": scene.get("name", scene["id"])}
                references.extend({"id": None, "url": event["url"], "use": use} for event in events
                                  if event.get("url") and event.get("volume", .25) > 0
                                  and event["start"] < span["end"] and event["end"] > span["start"])
        updated[path.stem] = {"stamp": stamp, "references": references}
        for reference in references:
            identity, url, use = reference["id"], reference["url"], reference["use"]
            for tag in (identity, url):
                if tag and use not in usages.setdefault(tag, []):
                    usages[tag].append(use)
    if updated != cache:
        core.atomic_json(cache_path, updated)
    result = []
    for identity, item in sorted(items.items()):
        if kind and item["kind"] != kind or available and not item["available"] or downloadable and not item["downloadable"]:
            continue
        if grep and grep.casefold() not in " ".join(str(item.get(k) or "") for k in
                                                   ("id", "name", "title", "tags", "category", "artist", "work")).casefold():
            continue
        uses = usages.get(identity, []) + usages.get(item.get("url"), [])
        unique = {(u["project"], u["scene"]): u for u in uses}
        result.append({k: item.get(k) for k in ("id", "name", "tags", "kind", "category", "seconds", "available", "downloadable", "url")}
                      | {"usedBy": list(unique.values())})
    return result


def _server_download(identity):
    # Explicitly bypass proxy settings only for this loopback request.
    opener = build_opener(ProxyHandler({}))
    request = Request("http://127.0.0.1:7863/api/sound-download",
                      data=json.dumps({"id": identity}).encode("utf-8"),
                      headers={"Content-Type": "application/json"})
    with opener.open(request, timeout=5) as response:
        job = json.load(response)
    if "jobId" not in job:
        raise ValueError("制作台没有返回下载任务 ID")
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        with opener.open("http://127.0.0.1:7863/api/job?id=" + core.safe_id(job["jobId"]), timeout=5) as response:
            value = json.load(response)
        if value["status"] == "completed":
            return value["result"]
        if value["status"] == "failed":
            raise ValueError(value.get("error", "制作台下载失败"))
        time.sleep(.4)
    raise ValueError("制作台下载尚未完成，请在制作台查看任务 " + job["jobId"])


def ensure_sounds(identities):
    if not identities:
        raise ValueError("sounds ensure 至少需要一个 ID")
    from sound_cache import ensure
    import requests
    result = []
    for identity in dict.fromkeys(identities):
        core.safe_id(identity)
        item = _sound_catalog().get(identity)
        if item is None:
            raise ValueError("找不到音源 ID：" + identity)
        if item["available"]:
            result.append(item)
            continue
        if not item["downloadable"]:
            raise ValueError("音源没有已核验的下载来源：" + identity)
        try:
            result.append(ensure(identity))
        except (requests.RequestException, ConnectionError, TimeoutError, OSError):
            try:
                result.append(_server_download(identity))
            except (OSError, ValueError, URLError, HTTPError):
                raise SoundDownloadError("SOUND_DOWNLOAD_EXTERNAL_REQUIRED：音源 " + identity +
                                         " 本地下载和 7863 代理下载均不可用，需要在沙箱外执行："
                                         "请从素材库下载 " + identity) from None
    return {"sounds": result}


def _effect_length(cue, cache):
    url = cue.get("url")
    maximum = cue.get("maxSeconds")
    if url not in cache:
        cache[url] = None
        if review._exists(url):
            cache[url] = core.probe_audio(core.asset_path(url))
    duration = cache[url]
    if maximum:
        duration = min(duration, float(maximum)) if duration is not None else float(maximum)
    return duration


def check_direction(project, finding):
    from mixing import effect_events

    computed = {s["index"]: s for s in plans(project)}
    durations = {}
    entries, _ = core.timeline(project)
    spans = {s["scene"]: s for s in core.scene_times(project)}
    by_id = {e["data"]["id"]: e for e in entries}
    for si, scene in enumerate(project["scenes"]):
        if not scene.get("soundCues") and not scene.get("se"):
            finding("no-sound-effects", "本场没有音效", "info", scene=si)
        per_line = {}
        valid = []
        for cue in scene.get("soundCues", []):
            lid = cue.get("lineId")
            entry = by_id.get(lid)
            offset = cue.get("offset", 0)
            if not isinstance(offset, (int, float)):
                finding("sound-offset", "音效 offset 未规范化为秒", "error", lid, si)
                continue
            # mixing.effect_events 会把负 offset 提前到上一句尾/本句 preGap（只截到场首），
            # 提前 0.5 s 左右是常用做法，最多容 5 s；anchor=scene 时 offset 相对场首，不按句长判。
            minimum = -5
            if entry and cue.get('anchor') != 'scene' and not minimum <= offset < float(entry["data"].get("duration", 3)):
                finding("sound-offset", f"音效 offset={offset:g}s 超出该句时长 {entry['data'].get('duration', 3):g}s", "warn", lid, si)
            valid.append(cue)
        scene_plan = computed[si]
        span = spans.get(si, {"start": 0, "end": 0})
        scene_start = scene_plan.get("start", span["start"])
        scene_end = scene_plan.get("end", span["end"])
        scene_entries = [entry for entry in entries if entry["scene"] == si]
        for cue in effect_events({"soundCues": valid}, scene_entries, scene_start, scene_end):
            length = _effect_length(cue, durations)
            if length is not None:
                at = cue["time"] - scene_start
                per_line.setdefault(cue.get("lineId"), []).append((at, at + length))
        for lid, effects in per_line.items():
            effects.sort()
            furthest = -1
            for start, end in effects:
                if start < furthest - .001:
                    finding("sound-overlap", f"同一句上的音效在 {start:.2f}s 重叠", "warn", lid, si)
                furthest = max(furthest, end)
        metrics = scene_plan["metrics"]
        if scene.get("cast") and metrics["seconds"] and not 8 <= metrics["bodyPerMinute"] <= 13:
            finding("motion-rate", f"身体动作 {metrics['bodyPerMinute']:.2f}/分，目标 8–13", "warn", scene=si)
        if scene.get("cast") and metrics["bodyEntries"] and metrics["captionAlignedShare"] < .6:
            finding("motion-caption-alignment", f"身体动作随字幕换页 {metrics['captionAlignedShare']:.1%}，目标 ≥60%", "warn", scene=si)
    from music import music_events
    previous = None
    for event in music_events(project):
        if not event.get('url'):
            # A stop cue (musicMuted, empty url) is silence, not a track: measure
            # the next change from the start of the previous audible track.
            continue
        if previous and event.get("url") != previous.get("url") and event["start"] - previous["start"] < 20:
            entry = next((e for e in reversed(entries) if e["start"] <= event["start"]), None)
            finding("music-change-too-soon", f"BGM 换曲距上次仅 {event['start'] - previous['start']:.2f}s，目标 ≥20s",
                    "warn", scene=entry["scene"] if entry else 0)
        if previous is None or event.get("url") != previous.get("url"):
            previous = event


def _current_clip(project, scene):
    p = review._load(project)
    _scene(p, scene)
    status = review._clip_status(p)["scenes"][scene]
    if status["stale"]:
        raise ValueError(f"第 {scene} 场预览片不存在或已过期，请从审片台渲染或运行 gws.py render {project} --scenes {scene}")
    clip = status["clip"]
    path = core.contained(core.OUTPUTS / "scenes" / project, core.ROOT / clip["file"])
    short = copy.deepcopy(p)
    short["scenes"] = [review._clip_scene(p, scene)]
    return short, clip, path


def frame_points(project, maximum=48):
    entries, seconds = core.timeline(project)
    points = [{"at": min(max(0, seconds - .04), e["start"] + float(c["start"]) + .3),
               "line": n, "lineId": e["data"]["id"], "cue": i, "text": str(c.get("text", ""))[:10]}
              for n, e in enumerate(entries, 1) for i, c in enumerate(e["data"].get("captionCues", []))]
    if len(points) > maximum:
        points = [points[round(i * (len(points) - 1) / (maximum - 1))] for i in range(maximum)]
    return points


def _font(size):
    from PIL import ImageFont
    candidates = [core.WORK / "tmp/msyh.ttc", Path(os.environ.get("WINDIR", "")) / "Fonts/msyh.ttc"]
    for path in candidates:
        if path.is_file():
            return ImageFont.truetype(str(path), size)
    return ImageFont.load_default()


def frames(project, scene):
    from PIL import Image, ImageDraw
    p, clip, path = _current_clip(project, scene)
    points = frame_points(p)
    if not points:
        raise ValueError("本场没有字幕页可抽帧")
    columns, width, height = min(4, len(points)), 384, 264
    sheet = Image.new("RGB", (columns * width, math.ceil(len(points) / columns) * height), "#161922")
    draw, font = ImageDraw.Draw(sheet), _font(16)
    for i, point in enumerate(points):
        result = core.run(["ffmpeg", "-v", "error", "-ss", f"{point['at']:.6f}", "-i", str(path),
                           "-frames:v", "1", "-vf", "scale=384:216:force_original_aspect_ratio=decrease,pad=384:216:(ow-iw)/2:(oh-ih)/2", "-f", "image2pipe", "-vcodec", "png", "pipe:1"],
                          capture_output=True, timeout=30)
        with Image.open(io.BytesIO(result.stdout)) as frame:
            frame = frame.convert("RGB")
            x, y = i % columns * width, i // columns * height
            sheet.paste(frame, (x, y))
        draw.text((x + 6, y + 219), f"{point['at']:.2f}s · 句{point['line']} p{point['cue']}", font=font, fill="white")
        draw.text((x + 6, y + 241), point["text"], font=font, fill="#b9c3d9")
    output = core.OUTPUTS / "scenes" / project / f"{scene:02}-frames.jpg"
    sheet.save(output, quality=90)
    return {"file": str(output), "frames": len(points), "fingerprint": clip["fingerprint"], "points": points}


def audio_sheet(project, scene):
    from PIL import Image, ImageDraw
    p, clip, path = _current_clip(project, scene)
    entries, total = core.timeline(p)
    result = core.run(["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "pipe:1"],
                      capture_output=True, timeout=60)
    samples = array.array("h")
    samples.frombytes(result.stdout)
    if sys.byteorder != "little":
        samples.byteswap()
    if not samples:
        raise ValueError("分场预览没有可读取的混音音轨")
    width, left, right = 1800, 310, 1770
    image = Image.new("RGB", (width, 330 + len(entries) * 32), "#161922")
    draw, font = ImageDraw.Draw(image), _font(16)
    x = lambda t: round(left + max(0, min(total, t)) / max(.001, total) * (right - left))
    draw.text((18, 12), f"{project} · s{scene:02} · 实际混音波形 / 逐句 / 音效与换曲", font=font, fill="white")
    draw.text((18, 40), "蓝色=台词  橙色=音效  绿色=BGM 换曲；横轴为分场秒数", font=font, fill="#bac4dc")
    for column in range(right - left):
        a, b = int(column * len(samples) / (right - left)), int((column + 1) * len(samples) / (right - left))
        segment = samples[a:max(a + 1, b)]
        low, high = min(segment) / 32768, max(segment) / 32768
        draw.line((left + column, 166 - high * 77, left + column, 166 - low * 77), fill="#78bbdc")
    for i in range(11):
        t = total * i / 10
        draw.line((x(t), 255, x(t), image.height - 12), fill="#30384c")
        draw.text((x(t) - 13, 260), f"{t:.1f}", font=font, fill="#b5bfd5")
    for n, entry in enumerate(entries, 1):
        line, y = entry["data"], 304 + (n - 1) * 32
        draw.text((15, y), f"{n:02} {line.get('speaker', '')} {entry['start']:.2f}–{entry['end']:.2f}s", font=font, fill="#b9c3d9")
        draw.rectangle((x(entry["start"]), y, x(entry["end"]), y + 20), fill="#303a4c")
        audio_end = min(entry["end"], entry["start"] + float(line.get("audioDuration") or line.get("duration", 3)))
        draw.rectangle((x(entry["start"]), y, x(audio_end), y + 20), fill="#305e89")
        draw.text((x(entry["start"]) + 3, y), str(line.get("translation") or line.get("text", ""))[:24], font=font, fill="white")
    from mixing import effect_events
    scene_data, durations = p["scenes"][0], {}
    markers = []
    for cue in effect_events(scene_data, entries, 0, total):
        at = cue["time"]
        length = _effect_length(cue, durations)
        markers.append({"kind": "se", "at": at, "end": at + (length or 0), "line": cue.get("lineId")})
    from music import music_events
    for event in music_events(p):
        markers.append({"kind": "bgm", "at": event["start"], "end": event["end"], "url": event.get("url")})
    for i, marker in enumerate(markers):
        color = "#e9a451" if marker["kind"] == "se" else "#75d7a6"
        at = x(marker["at"])
        draw.line((at, 80, at, image.height - 12), fill=color, width=2)
        draw.text((at + 3, 65 + i % 3 * 18), f"{marker['kind']} {marker['at']:.2f}s", font=font, fill=color)
        if marker["kind"] == "se":
            draw.rectangle((at, 240, max(at + 1, x(marker["end"])), 250), fill=color)
    output = core.OUTPUTS / "scenes" / project / f"{scene:02}-audio-sheet.png"
    image.save(output)
    return {"file": str(output), "seconds": total, "fingerprint": clip["fingerprint"], "markers": markers}


def director_brief(project, scenes, output):
    p = review._load(project)
    scenes = list(range(len(p["scenes"]))) if scenes is None else list(dict.fromkeys(scenes))
    for index in scenes:
        _scene(p, index)
    path = core.ROOT / "briefs/director-template.md"
    if not path.is_file():
        raise FileNotFoundError("本机缺少导演简报模板 briefs/director-template.md")
    template = path.read_text("utf-8")
    steps = "\n".join(f"- 场 {i}：{p['scenes'][i].get('name', '')}；`python -B gws.py pack {project} --scene {i} -o work/tmp/director-{project}-s{i:02}.md`" for i in scenes)
    content = template.replace("{{project}}", project).replace("{{date}}", datetime.now().strftime("%Y-%m-%d"))
    content = content.replace("{{scenes}}", " ".join(map(str, scenes))).replace("{{scene_steps}}", steps)
    path = write_output(output, content)
    return {"file": str(path), "project": project, "scenes": scenes}
