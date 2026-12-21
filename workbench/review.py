"""File-backed review data shared by the local workbench and gws.py.

Only the standard library and core are imported here. Speech and rendering helpers
are loaded inside their actions, so listing or editing never loads an ASR model.
"""
from __future__ import annotations

import copy
import csv
import functools
import hashlib
import io
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import threading
import uuid
import zipfile
from datetime import datetime
from itertools import groupby
from pathlib import Path
from urllib.parse import urlencode

import core
from voiceless import is_silent_reaction, is_voiceless


LOCK = threading.RLock()
RENDER_LOCK = threading.Lock()
SPEECH_LOCK = threading.RLock()
BY = {"human", "codex", "claude", "gemini", "check"}
VERDICTS = ("ok", "redo", "rewrite", "hold")
EMOTIONS = {"calm", "happy", "shy", "surprised", "sad", "angry", "thinking"}
VOICE_STYLES = {
    "auto", "calm", "sad", "crying", "worried", "nervous", "angry",
    "surprised", "embarrassed", "relaxed", "happy", "sarcastic",
    "whispering", "confident", "confused", "grateful",
}
PATCH_FIELDS = {
    "translation", "text", "preGap", "postGap", "voiceStyle", "emotion",
    "motion", "face", "eyeDirection", "actingNotes", "hideDialogue",
    "actingCues", "fishText",
}
SHEET_DEFAULTS = {
    "emotion": "calm", "voiceStyle": "auto", "motion": "", "face": "",
    "eyeDirection": "auto", "actingNotes": "", "preGap": 0, "postGap": 0,
    "actingCues": [],
}
SCENE_DEFAULTS = {"bgm": "", "bgmVolume": .25, "musicCues": [], "soundCues": [], "musicReason": ""}
PATCH_FIELDS.update(core.PERFORMANCE_FIELDS)
SHEET_DEFAULTS.update(core.PERFORMANCE_FIELDS)
SCENE_DEFAULTS.update(core.PERFORMANCE_FIELDS)
SCENE_DEFAULTS['musicMuted'] = False
WRITE_ACTIONS = {"patch", "apply", "choose", "rollback", "sync-text", "emotion-apply", "recaption"}
AUDIT_FIELDS = ("passed", "issues", "moraPerSecond", "pauses", "similarity")


def _now():
    return datetime.now().astimezone().isoformat(timespec="microseconds")


def _timestamp(value):
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError, OverflowError):
        return 0


def _by(value):
    if value not in BY:
        raise ValueError("by 必须为 human/codex/claude/gemini/check")
    return value


def _path(project):
    return core.PROJECTS / (core.safe_id(project) + ".json")


def _folder(project):
    return core.WORK / "review" / core.safe_id(project)


def _candidate_guard(project):
    from voice_refs import exclusive

    return exclusive(_folder(project) / "candidates.lock")


def _stamp(path):
    try:
        stat = Path(path).stat()
        return [stat.st_mtime_ns, stat.st_size]
    except FileNotFoundError:
        return None


def _load(project):
    value = core.read_json(_path(project))
    if not value:
        raise FileNotFoundError("找不到工程：" + project)
    return value


def _locate(project, line):
    for si, scene in enumerate(project["scenes"]):
        for li, item in enumerate(scene["lines"]):
            if item["id"] == line:
                return si, li, item
    raise ValueError("找不到台词：" + str(line))


def _audio(line):
    return line.get("audioPlayback") or line.get("audio") or None


def adv_tracks(project, scene_index):
    """Read-only ADV export; dictionaries are accepted for offline fixtures."""
    from sc_adv import tracks
    with LOCK:
        return tracks(_load(project) if isinstance(project, str) else project, scene_index)


def _state(line):
    if not _audio(line):
        return "missing"
    if (("audioText" in line and line["audioText"] != line.get("text", "")) or
            ("audioVoiceStyle" in line and line["audioVoiceStyle"] != line.get("voiceStyle", "auto")) or
            ("audioFishText" in line and line["audioFishText"] != (line.get("fishText") or (line.get("fishTake") or {}).get("request", "")))):
        return "stale"
    return "locked" if line.get("lockedAudio") else "voiced"


def _current_take(line):
    if (line.get("audioProvider") or line.get("voiceProvider")) == "irodori":
        return line.get("irodoriTake") or {}
    return line.get("fishTake") or {}


def _audit(line):
    take = _current_take(line)
    audit = take.get("audit")
    if not isinstance(audit, dict):
        return None
    return {**{key: copy.deepcopy(audit.get(key)) for key in AUDIT_FIELDS},
            "take": take.get("take"), "variant": take.get("variant")}


def _speakers():
    result = {
        c["id"]: {"name": c.get("nameZh", c["name"]), "color": c.get("color", "#888888"),
                  "avatar": c.get("avatar", "")}
        for c in core.characters()
    }
    for identity, name in (("producer", "制作人"), ("president", "社长"), ("narrator", "旁白")):
        result.setdefault(identity, {"name": name, "color": "#888888", "avatar": ""})
    return result


def _film(project, videos=None):
    identity = project["id"]
    videos = videos if videos is not None else core.read_json(core.OUTPUTS / "videos.json", [])
    registered = [v for v in videos if v.get("projectId") == identity]
    paths = [core.OUTPUTS / (identity + ".mp4"), core.OUTPUTS / (identity + "-v10.mp4")]
    paths.extend(core.contained(core.OUTPUTS, v["name"]) for v in reversed(registered) if v.get("name"))
    for path in paths:
        if not path.is_file():
            continue
        stat = path.stat()
        known = next((v for v in reversed(registered) if v.get("name") == path.name), {})
        return {"url": core.media_url("outputs", path.relative_to(core.OUTPUTS)), "name": path.name,
                "bytes": stat.st_size, "seconds": known.get("seconds", core.timeline(project)[1]),
                "mtime": stat.st_mtime, "stale": stat.st_mtime < _timestamp(project.get("updatedAt"))}
    return None


def log(project, since=0):
    core.safe_id(project)
    try:
        since = int(since)
    except (TypeError, ValueError):
        raise ValueError("since 必须为非负整数") from None
    if since < 0:
        raise ValueError("since 必须为非负整数")
    items = []
    path = _folder(project) / "log.jsonl"
    if path.exists():
        for raw in path.read_text("utf-8").splitlines():
            if raw.strip():
                items.append(json.loads(raw))
    seq = max((item["seq"] for item in items), default=0)
    return {"seq": seq, "items": [item for item in items if item["seq"] > since]}


def _record(project, action, by="codex", line=None, scene=None, before=None, after=None, note=""):
    _by(by)
    with LOCK:
        event = {"seq": log(project)["seq"] + 1, "at": _now(), "by": by, "action": action,
                 "line": line, "scene": scene, "before": before, "after": after, "note": note or ""}
        folder = _folder(project)
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "log.jsonl").open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(event, ensure_ascii=False) + "\n")
        return event


def _public_revision(revision):
    return {key: value for key, value in revision.items() if key != "backup"}


def revisions(project):
    _load(project)
    return [_public_revision(item) for item in core.read_json(_folder(project) / "revisions.json", [])]


def _save(old, changed, changes, by, summary):
    """Use core's pre-save backup as the revision snapshot, without duplicating it."""
    identity = changed["id"]
    history = core.WORK / "history" / identity
    previous = set(history.glob("*.json"))
    core.save_project(changed)
    backups = set(history.glob("*.json")) - previous
    if not backups:
        backup = history / ("review-" + uuid.uuid4().hex + ".json")
        core.atomic_json(backup, old)
    else:
        backup = max(backups, key=lambda p: p.stat().st_mtime_ns)
    # core uses whole seconds. Preserve an ordering for two edits in one second.
    if _timestamp(changed["updatedAt"]) <= _timestamp(old.get("updatedAt")):
        changed["updatedAt"] = _now()
        core.atomic_json(_path(identity), changed)
    revision = {"id": "r-" + uuid.uuid4().hex[:12], "at": _now(), "by": by,
                "summary": summary, "changes": changes, "backup": str(backup.relative_to(core.ROOT)).replace("\\", "/")}
    path = _folder(identity) / "revisions.json"
    core.atomic_json(path, (core.read_json(path, []) + [revision])[-20:])
    return _public_revision(revision)


def _mutate(project, edit, *, by="codex", action="patch", note="", line=None, watched=()):
    """Serialize edits and retry once if any input was replaced by another process.

    edit receives fresh primary/source dictionaries on each attempt; it must return
    (changes, extra). No writes or other irreversible work belong in edit.
    """
    _by(by)
    with LOCK:
        for attempt in range(2):
            path = _path(project)
            stamp = _stamp(path)
            current = _load(project)
            source_id = current.get("revisionOf")
            source_path = _path(source_id) if source_id and source_id != project else None
            source_stamp = _stamp(source_path) if source_path else None
            source = core.read_json(source_path) if source_stamp else None
            observed = {Path(p): _stamp(p) for p in watched}
            before = copy.deepcopy(current)
            source_before = copy.deepcopy(source)
            changes, extra = edit(current, source)
            source_changes = (extra or {}).pop("_sourceChanges", [])
            if changes:
                if current.get('stylePreset') == 'narcissuu':
                    from narcissuu_preset import replan_narcissuu, speaker_shots_enabled

                    if speaker_shots_enabled(current) or current.get('performancePlugin', {}).get('retimeV2'):
                        def timing(scene):
                            return [(line['id'], *(line.get(key) for key in
                                     ('audio', 'audioFingerprint', 'audioDuration', 'duration', 'preGap', 'postGap')))
                                    for line in scene['lines']]

                        previous = {scene['id']: timing(scene) for scene in before['scenes']}
                        indexes = [i for i, scene in enumerate(current['scenes'])
                                   if (scene['lines'] or 'edSequence' not in scene)
                                   and timing(scene) != previous.get(scene['id'])]
                        if indexes:
                            replan_narcissuu(current, indexes)
                core.validate_project(current)
            if source_changes:
                core.validate_project(source)
            # Track implicit stale-audio fields as well as the explicit text edit.
            related = []
            for lid in dict.fromkeys(c["line"] for c in source_changes):
                ssi, _, original = _locate(source_before, lid)
                updated = _locate(source, lid)[2]
                for key in original.keys() | updated.keys():
                    if original.get(key) != updated.get(key) or (key in original) != (key in updated):
                        related.append({"project": source_id, "line": lid, "scene": ssi, "field": key,
                                        "before": original.get(key), "after": updated.get(key),
                                        "hadBefore": key in original, "hadAfter": key in updated,
                                        "lineAfterHash": hashlib.sha256(json.dumps(updated, sort_keys=True, ensure_ascii=False).encode()).hexdigest()})
            conflict = (_stamp(path) != stamp or
                        (source_path is not None and _stamp(source_path) != source_stamp) or
                        any(_stamp(p) != value for p, value in observed.items()))
            if conflict:
                if attempt == 0:
                    continue
                raise ValueError("工程被其他进程修改，请重试")
            revision = None
            if changes:
                revision = _save(before, current, changes + related, by, note or action)
                _record(project, action, by, line=line,
                        scene=next((c.get("scene") for c in changes if c.get("line") == line), None) if line else None,
                        before=[{k: v for k, v in c.items() if k != "after"} for c in changes],
                        after=changes, note=note)
            if source_changes:
                _save(source_before, source, source_changes, by, "同步审片台文本：" + project)
                _record(source_id, "sync-text", by, line=line, before=source_changes,
                        after=source_changes, note="来源：" + project)
            return {"project": current, "revision": revision, "changes": changes, **(extra or {})}


def _stats(rows, findings):
    rates = [r["audit"]["moraPerSecond"] for r in rows if r["audit"] and
             isinstance(r["audit"].get("moraPerSecond"), (int, float))]
    pauses = []
    for previous, current in zip(rows, rows[1:]):
        tail = previous["postGap"]
        if previous["audioDuration"] is not None:
            tail = max(0, previous["duration"] - previous["audioDuration"])
        pauses.append(max(0, current["start"] - previous["end"]) + tail)
    return {"lines": len(rows), "voiced": sum(bool(r["audio"]) for r in rows),
            "fishVoiced": sum(bool(r["audio"]) and r["provider"] == "fish" for r in rows),
            "auditFailed": sum(r["audit"] is not None and r["audit"].get("passed") is False for r in rows),
            "missing": sum(r["state"] == "missing" for r in rows),
            "stale": sum(r["state"] == "stale" for r in rows),
            "flagged": len(flagged_ids(rows, findings)),
            "marks": {v: sum(bool(r["mark"] and r["mark"]["verdict"] == v) for r in rows) for v in VERDICTS},
            "medianMoraPerSecond": round(statistics.median(rates), 3) if rates else None,
            "medianPause": round(statistics.median(pauses), 3) if pauses else None}


def flagged_ids(rows, findings):
    return {f["line"] for f in findings if f.get("line") and f.get("severity") in ("error", "warn")}


def error_reasons(rows, findings):
    """The actionable recording inbox deliberately excludes warning-only lines."""
    result = {}
    for row in rows:
        if row["audit"] is not None and row["audit"].get("passed") is False:
            result[row["id"]] = ["自检未过：" + ", ".join(row["audit"].get("issues") or [])]
    for item in findings:
        if item.get("severity") == "error" and item.get("line"):
            reasons = result.setdefault(item["line"], [])
            if item["message"] not in reasons:
                reasons.append(item["message"])
    return result


def project_kind(identity, lines):
    prefixes = ("zz-", "demo-", "short-test", "voice-compare", "verification", "performance-",
                "motion-voice", "voice-preflight", "dryrun-", "presence-test", "fish-v10-test")
    return "test" if lines < 40 or identity.startswith(prefixes) or identity.endswith(
        ("-benchmark", "-check", "-verified")) else "main"


def _rows(project, speakers, marks, candidates):
    entries, _ = core.timeline(project)
    rows = []
    for n, entry in enumerate(entries, 1):
        line = entry["data"]
        scene = project["scenes"][entry["scene"]]
        silent = is_voiceless(project, line)
        audio = None if silent else _audio(line)
        tail_trim = None if silent else (line.get("audit") or {}).get("tailTrim")
        rows.append({
            "n": n, "sceneIndex": entry["scene"], "sceneId": scene["id"], "index": entry["line"],
            "id": line["id"], "speaker": line.get("speaker", "narrator"),
            "speakerName": speakers.get(line.get("speaker"), {}).get("name", line.get("speaker", "")),
            "text": line.get("text", ""), "translation": line.get("translation", ""),
            **{key: line.get(key) for key in ("fishText", "fishFamily", "fishTextBy")},
            "start": entry["start"], "end": entry["end"], "duration": float(line.get("duration", 3)),
            "audioDuration": line.get("audioDuration"), "preGap": float(line.get("preGap", 0)),
            "postGap": float(line.get("postGap", 0)),
            **{key: line.get(key, value) for key, value in SHEET_DEFAULTS.items()
               if key not in ("preGap", "postGap")},
            "audio": audio, "provider": line.get("audioProvider") or line.get("voiceProvider") or project.get("ttsProvider"),
            "state": ("silent" if silent or (project.get("stylePreset") == "narcissuu" and line.get("skipTts")
                      and not audio) else _state(line)), "audit": None if silent else _audit(line), "mark": marks.get(line["id"]),
            **({"tailTrim": copy.deepcopy(tail_trim)} if tail_trim else {}),
            "candidates": len(candidates.get(line["id"], [])),
            "cues": [{key: c.get(key) for key in ("start", "end", "text")} for c in line.get("captionCues", [])],
            "cuesInvalidated": bool(line.get("cuesInvalidated", False)),
            "actingCuesArchived": copy.deepcopy(line.get("actingCuesArchived")),
        })
    return rows


def table(project):
    with LOCK:
        p = _load(project)
        folder = _folder(project)
        speakers = _speakers()
        marks = core.read_json(folder / "marks.json", {"lines": {}})["lines"]
        candidates = core.read_json(folder / "candidates.json", {})
        findings = core.read_json(folder / "findings.json", {"items": []})["items"]
        rows = _rows(p, speakers, marks, candidates)
        flags = flagged_ids(rows, findings)
        clips = {s["id"]: s["clip"] for s in _clip_status(p)["scenes"]}
        scenes = []
        for span in core.scene_times(p):
            index = span["scene"]
            scene = p["scenes"][index]
            selected = [r for r in rows if r["sceneIndex"] == index]
            scenes.append({"index": index, "id": scene["id"], "name": scene.get("name", scene["id"]),
                           "start": span["start"], "end": span["end"], "lines": len(selected),
                           "voiced": sum(bool(r["audio"]) for r in selected),
                           "flagged": sum(r["id"] in flags for r in selected),
                           "background": scene.get("background"), "bgm": scene.get("bgm"),
                           "cast": [c.get("character", c.get("idol")) for c in scene.get("cast", [])],
                           "clip": clips.get(scene["id"])})
        metadata = {key: p.get(key) for key in ("id", "title", "updatedAt", "revisionOf", "ttsProvider")}
        metadata.update(seconds=core.timeline(p)[1], film=_film(p))
        return {"project": metadata, "speakers": speakers, "scenes": scenes, "lines": rows,
                "findings": findings, "stats": _stats(rows, findings), "seq": log(project)["seq"]}


def projects():
    with LOCK:
        cache_path = core.WORK / "review" / "index.json"
        cache = core.read_json(cache_path, {})
        updated = {}
        videos = core.read_json(core.OUTPUTS / "videos.json", [])
        for path in core.PROJECTS.glob("*.json"):
            identity = core.safe_id(path.stem)
            signature = [3, _stamp(path), *[_stamp(_folder(identity) / name) for name in ("marks.json", "findings.json")]]
            saved = cache.get(identity, {})
            if saved.get("signature") == signature:
                item = copy.deepcopy(saved["summary"])
                # Refresh film availability without loading the 4–13 MB project.
                proxy = {"id": identity, "updatedAt": item["updatedAt"], "scenes": []}
                film = _film(proxy, videos)
                if film and not film["seconds"]:
                    film["seconds"] = item["seconds"]
                item["film"] = film
            else:
                p = core.read_json(path)
                marks = core.read_json(_folder(identity) / "marks.json", {"lines": {}})["lines"]
                findings = core.read_json(_folder(identity) / "findings.json", {"items": []})["items"]
                rows = _rows(p, {}, marks, {})
                stats = _stats(rows, findings)
                item = {"id": identity, "title": p.get("title", identity), "updatedAt": p.get("updatedAt", ""),
                        "scenes": len(p["scenes"]), **{key: stats[key] for key in ("lines", "voiced", "fishVoiced", "auditFailed", "flagged", "marks")},
                        "seconds": core.timeline(p)[1], "film": _film(p, videos)}
            item["kind"] = project_kind(identity, item["lines"])
            updated[identity] = {"signature": signature, "summary": item}
        if updated != cache:
            core.atomic_json(cache_path, updated)
        return sorted((v["summary"] for v in updated.values()), key=lambda x: _timestamp(x["updatedAt"]), reverse=True)


def line_detail(project, line):
    with LOCK:
        p = _load(project)
        si, _, item = _locate(p, line)
        view = table(project)
        take = _current_take(item)
        memory = item.get("memoryDelivery")
        if isinstance(memory, dict):
            memory = {k: v for k, v in memory.items() if isinstance(v, (str, int, float, bool, type(None)))}
        else:
            memory = None
        return {"row": next(r for r in view["lines"] if r["id"] == line),
                "fields": {k: v for k, v in item.items() if isinstance(v, (str, int, float, bool, type(None)))},
                "request": take.get("request"), "transcript": (take.get("audit") or {}).get("transcript"),
                "candidates": core.read_json(_folder(project) / "candidates.json", {}).get(line, []),
                "captionCues": item.get("captionCues", []),
                "direction": {"directionReason": item.get("directionReason", ""), "memoryDelivery": memory,
                              "stagingNotes": p["scenes"][si].get("stagingNotes", "")},
                "history": [event for event in log(project)["items"] if event.get("line") == line or
                            any(c.get("line") == line for c in (event.get("after") or []) if isinstance(c, dict))]
                }


def mark(project, line, verdict=None, note="", by="codex"):
    _by(by)
    if verdict == "clear":
        verdict = None
    if verdict not in (*VERDICTS, None):
        raise ValueError("无效的审片标记")
    if not isinstance(note, str) or len(note) > 5000:
        raise ValueError("note 应为不超过 5000 字的文本")
    with LOCK:
        for attempt in range(2):
            stamp = _stamp(_path(project))
            p = _load(project)
            si, _, _ = _locate(p, line)
            path = _folder(project) / "marks.json"
            marks = core.read_json(path, {"lines": {}})
            before = marks["lines"].get(line)
            value = {"verdict": verdict, "note": note, "by": by, "at": _now()} if verdict else None
            if _stamp(_path(project)) != stamp:
                if attempt == 0:
                    continue
                raise ValueError("工程被其他进程修改，请重试")
            if value:
                marks["lines"][line] = value
            else:
                marks["lines"].pop(line, None)
            core.atomic_json(path, marks)
            _record(project, "mark", by, line, si, before, value, note)
            return {"row": line_detail(project, line)["row"]}


def _number(value, key, lower, upper):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not lower <= value <= upper:
        raise ValueError(f"{key} 必须在 {lower}–{upper} 之间")
    return float(value)


def timing_words(line):
    """Fish word clocks are relative to each speech segment, captions to the line."""
    words = []
    for segment in line.get("speechSegments", []):
        base = float(segment.get("start", 0))
        for word in segment.get("timingWords", []):
            text = word.get("word", word.get("text", ""))
            if text:
                words.append({"start": base + float(word.get("start", 0)),
                              "end": base + float(word.get("end", word.get("start", 0))), "word": text})
    return sorted(words, key=lambda w: w["start"])


def word_time(line, word):
    if not isinstance(word, str) or not word.strip():
        raise ValueError("word 必须是非空字符串")
    words = timing_words(line)
    # Whisper may split お願い into お / 願 / い. Match across token boundaries.
    compact = lambda s: re.sub(r"\s+", "", s)
    text, offsets = "", []
    for item in words:
        token = compact(item["word"])
        offsets.extend([item["start"]] * len(token))
        text += token
    pos = text.find(compact(word))
    if pos < 0:
        raise ValueError("词时间中找不到「" + word + "」，请用 cue 或 at 定位")
    return offsets[pos]


# 标点与空白归一正则：用于判断改词是否仅涉及标点或空白字符。
_PUNCT_WS_RE = re.compile(r"[\s\u3000。、，,．.！？!?：:；;「」『』（）()【】\[\]《》<>〈〉“”\"'‘’…—–\-·・~〜～]+")
# 衣装动画索引缓存：按 outfit_id -> (data_json_stamp, anim_info)，避免逐句读盘。
_OUTFIT_ANIMATIONS_CACHE = {}
# 兜底意图动作族映射，来源：studio/web/motion-plan.js 第 2 行 POSES 常量。
_FALLBACK_POSES = {
    "neutral": ["wait", "wait2"],
    "concern": ["sad2", "think", "sad1", "wait4", "wait"],
    "pleading": ["sad1", "cry1", "sad2", "think", "wait"],
    "defensive": ["anger1", "anger2", "think", "wait4", "wait"],
    "soft": ["smile2", "smile1", "wait"],
    "affection": ["shy1", "shy2", "smile2", "wait"],
    "reveal": ["surp2", "surp1", "wait"],
}
_EMOTION_TO_INTENT = {
    "calm": "neutral", "sad": "concern", "thinking": "concern",
    "angry": "defensive", "happy": "soft", "shy": "affection", "surprised": "reveal",
}
# 兜底表情族映射，来源：studio/director.py apply_animation()。
_FACE_FAMILIES = {
    "sad": ("face_sad", "face_cry", "face_serious", "face_wait", "blank"),
    "cry": ("face_cry", "face_sad", "face_wait", "blank"),
    "happy": ("face_smile", "face_smile1", "face_smile2", "face_wait", "blank"),
    "shy": ("face_shy", "face_shy2", "face_smile", "face_wait", "blank"),
    "angry": ("face_anger", "face_anger1", "face_serious", "face_wait", "blank"),
    "thinking": ("face_serious", "face_wait", "blank"),
    "surprised": ("face_surp", "face_wait", "blank"),
    "calm": ("face_wait", "blank"),
}


def strip_punct_ws(text):
    return _PUNCT_WS_RE.sub("", str(text or ""))


def only_punct_or_ws_changed(text_before, text_after, trans_before, trans_after):
    return (strip_punct_ws(text_before) == strip_punct_ws(text_after) and
            strip_punct_ws(trans_before) == strip_punct_ws(trans_after))


def caption_page_texts(pages):
    result = []
    for page in pages or ():
        if isinstance(page, dict):
            result.append(str(page.get("text", page.get("zh", ""))))
        else:
            result.append(str(page or ""))
    return result


def same_caption_pages(pages_before, pages_after):
    before = caption_page_texts(pages_before)
    after = caption_page_texts(pages_after)
    if len(before) != len(after):
        return False
    return all(strip_punct_ws(a) == strip_punct_ws(b) for a, b in zip(before, after))


def should_preserve_cues(text_before, text_after, trans_before, trans_after, pages_before, pages_after):
    """仅改标点或空白、且字幕页数量与每页内容均未变时保留 actingCues。"""
    if not only_punct_or_ws_changed(text_before, text_after, trans_before, trans_after):
        return False
    if pages_before or pages_after:
        return same_caption_pages(pages_before, pages_after)
    return True


@functools.lru_cache(maxsize=1)
def motion_poses():
    """读取 studio/web/motion-plan.js 的 POSES 表，失败时使用同源常量兜底。"""
    try:
        source = (core.ROOT / "web/motion-plan.js").read_text("utf-8")
        match = re.search(r"const POSES=\{(.*?)\};", source)
        if match:
            parsed = {}
            for intent, raw_list in re.findall(r"([a-zA-Z]+):\[([^\]]*)\]", match[1]):
                parsed[intent] = re.findall(r"'([^']+)'|\"([^\"]+)\"", raw_list)
                parsed[intent] = [a or b for a, b in parsed[intent]]
            if parsed:
                return parsed
    except OSError:
        pass
    return copy.deepcopy(_FALLBACK_POSES)


def get_outfit_animations(outfit_id, outfits_by_id=None, local_cache=None):
    """基于 core.catalog() 与文件签名缓存衣装动画索引，避免逐句读盘。"""
    if not outfit_id:
        return None
    if not core.CONFIG['eidolon_root'] and outfit_id == core.UNMOUNTED_OUTFIT:
        return None
    if local_cache is not None and outfit_id in local_cache:
        return local_cache[outfit_id]
    if outfits_by_id is None:
        outfits_by_id = {o["id"]: o for o in core.catalog()["outfits"]}
    outfit = outfits_by_id.get(outfit_id)
    if not outfit or not outfit.get("url"):
        if local_cache is not None:
            local_cache[outfit_id] = None
        return None
    try:
        path = core.asset_path(outfit["url"].rstrip("/") + "/data.json")
    except ValueError:
        if local_cache is not None:
            local_cache[outfit_id] = None
        return None
    stamp = _stamp(path)
    if stamp is None:
        if local_cache is not None:
            local_cache[outfit_id] = None
        return None
    cached = _OUTFIT_ANIMATIONS_CACHE.get(outfit_id)
    if cached and cached[0] == stamp:
        info = cached[1]
    else:
        data = core.read_json(path)
        if not data or not isinstance(data.get("animations"), dict):
            if local_cache is not None:
                local_cache[outfit_id] = None
            return None
        names = sorted(data["animations"])
        info = {
            "outfit": outfit_id,
            "body": [n for n in names if not n.startswith(("face_", "mouth_", "lip_", "eye_")) and n != "blank"],
            "face": [n for n in names if n.startswith("face_") or n == "blank"],
            "all": names,
            "allSet": frozenset(names),
        }
        _OUTFIT_ANIMATIONS_CACHE[outfit_id] = (stamp, info)
    if local_cache is not None:
        local_cache[outfit_id] = info
    return info


def suggest_animation(missing_name, kind, anim_info, *, intent=None, emotion=None, limit=3):
    """在当前衣装实际存在的动画里，优先按同意图/表情族给出替代建议。"""
    if not anim_info:
        return []
    is_face = kind == "face" or str(missing_name).startswith("face_")
    available = anim_info["face"] if is_face else anim_info["body"]
    avail_set = set(available)
    if not available:
        return []
    candidates = []
    if is_face:
        lower = str(missing_name).lower()
        family = None
        for prefix, key in (("face_cry", "cry"), ("face_sad", "sad"), ("face_smile", "happy"),
                            ("face_shy", "shy"), ("face_anger", "angry"), ("face_serious", "thinking"),
                            ("face_surp", "surprised"), ("face_wait", "calm")):
            if lower.startswith(prefix):
                family = key
                break
        if family is None and emotion in _FACE_FAMILIES:
            family = emotion
        if family:
            candidates.extend(_FACE_FAMILIES[family])
        candidates.extend(("face_wait", "blank"))
    else:
        poses = motion_poses()
        family = intent if intent in poses else None
        if family is None:
            for key, items in poses.items():
                if missing_name in items:
                    family = key
                    break
        if family is None:
            lower = str(missing_name).lower()
            for prefix, key in (("cry", "pleading"), ("sad", "concern"), ("think", "concern"),
                                ("anger", "defensive"), ("smile", "soft"), ("shy", "affection"),
                                ("surp", "reveal"), ("wait", "neutral")):
                if lower.startswith(prefix):
                    family = key
                    break
        if family is None and emotion in _EMOTION_TO_INTENT:
            family = _EMOTION_TO_INTENT[emotion]
        if family and family in poses:
            candidates.extend(poses[family])
        stem = re.sub(r"\d+$", "", str(missing_name))
        if stem and len(stem) >= 3:
            candidates.extend(n for n in available if n.startswith(stem))
        candidates.append("wait")
    picked = []
    for name in candidates:
        if name in avail_set and name != missing_name and name not in picked:
            picked.append(name)
            if len(picked) >= limit:
                break
    if not picked:
        picked = [n for n in available if n != missing_name][:limit]
    return picked


def check_line_outfit_actions(line, outfit_id, anim_info):
    """检查单句 motion / face 与 actingCues 中的动画是否在当前衣装中存在。"""
    if not anim_info:
        return []
    all_set = anim_info["allSet"]
    emotion = line.get("emotion")
    missing = []
    for field in ("motion", "face"):
        value = line.get(field)
        if value and value != "auto" and value not in all_set:
            missing.append({
                "field": field,
                "name": value,
                "suggestions": suggest_animation(value, field, anim_info, emotion=emotion),
            })
    for idx, cue in enumerate(line.get("actingCues") or []):
        if not isinstance(cue, dict):
            continue
        cue_intent = cue.get("intent")
        for field in ("motion", "face"):
            value = cue.get(field)
            if value and value != "auto" and value not in all_set:
                missing.append({
                    "field": f"actingCues[{idx}].{field}",
                    "cue": cue.get("cue"),
                    "name": value,
                    "suggestions": suggest_animation(value, field, anim_info, intent=cue_intent, emotion=emotion),
                })
    return missing


def actor_animations(scene, speaker, outfits=None):
    member = next((c for c in scene.get("cast", []) if c.get("character", c.get("idol")) == speaker), None)
    # Stage.draw renders spriteUrl directly, without a Spine outfit. Keep
    # these actors in the shot so check() can report the actual item warnings.
    if member is None or member.get("type") == "silhouette" or member.get("spriteUrl"):
        return {"outfit": None, "body": [], "face": [], "all": []}
    if not core.CONFIG['eidolon_root'] and member.get("outfit") == core.UNMOUNTED_OUTFIT:
        return {"outfit": None, "body": [], "face": [], "all": []}
    outfits_by_id = {o["id"]: o for o in (core.catalog()["outfits"] if outfits is None else outfits)}
    outfit = outfits_by_id.get(member.get("outfit"))
    if not outfit or not outfit.get("url"):
        raise ValueError("找不到角色当前衣装：" + str(member.get("outfit")))
    info = get_outfit_animations(member.get("outfit"), outfits_by_id)
    if info is None:
        raise ValueError("当前衣装骨架不可读：" + str(member.get("outfit")))
    return {k: info[k] for k in ("outfit", "body", "face", "all")}


def normalize_acting_cues(cues, line, scene):
    if not isinstance(cues, list) or len(cues) > 100:
        raise ValueError("actingCues 应为不超过 100 条的列表（导演模板每句最多 3 条）")
    if not cues:
        return []
    pages = line.get("captionCues") or []
    if not pages:
        raise ValueError("actingCues 需要已有 captionCues 字幕页")
    intents = set(motion_poses())
    animations = None
    result, seen = [], set()
    for cue in cues:
        if not isinstance(cue, dict) or set(cue) - {"cue", "at", "word", "intent", "motion", "face", "eye", "note", "reason"}:
            raise ValueError("actingCues 字段无效")
        selectors = set(cue) & {"cue", "at", "word"}
        if len(selectors) != 1:
            raise ValueError("每条 actingCue 必须且只能用 cue / at / word 之一定位")
        if "cue" in cue:
            index = cue["cue"]
            if type(index) is not int or not 0 <= index < len(pages):
                raise ValueError("actingCue cue 字幕页下标无效")
        else:
            at = word_time(line, cue["word"]) if "word" in cue else _number(cue["at"], "at", 0, float(line.get("duration", 3)))
            index = next((i for i, page in enumerate(pages) if float(page["start"]) <= at < float(page["end"])), None)
            if index is None:
                raise ValueError("actingCue 时间不在任何字幕页内")
        if index in seen:
            raise ValueError("同一字幕页不能重复指定 actingCues")
        seen.add(index)
        clean = {"cue": index}
        for key in ("intent", "motion", "face", "eye", "note", "reason"):
            if key not in cue:
                continue
            value = cue[key]
            if not isinstance(value, str) or not value or len(value) > (5000 if key in {"note", "reason"} else 200):
                raise ValueError("actingCue 字段必须是非空文本：" + key)
            if key == "intent" and value not in intents:
                raise ValueError("actingCue intent 不在 motion-plan.js 的 POSES 中：" + value)
            if key == "eye" and value not in {"front", "left", "right", "auto"}:
                raise ValueError("actingCue eye 无效")
            if key in {"motion", "face"}:
                if animations is None:
                    animations = actor_animations(scene, line.get("speaker"))["all"]
                if value not in animations:
                    raise ValueError("当前衣装没有动画：" + value)
            clean[key] = value
        if not set(clean) & {"intent", "motion", "face", "eye"}:
            raise ValueError("actingCue 至少指定 intent / motion / face / eye 一项")
        result.append(clean)
    return sorted(result, key=lambda c: c["cue"])


def _fields(fields):
    if not isinstance(fields, dict) or not fields:
        raise ValueError("fields 需要至少一个可修改字段")
    unknown = set(fields) - PATCH_FIELDS
    if unknown:
        raise ValueError("不允许修改字段：" + ", ".join(sorted(unknown)))
    result = copy.deepcopy(fields)
    for key, value in fields.items():
        if key in core.PERFORMANCE_FIELDS:
            core.validate_performance_fields({key: value})
        elif key == "actingCues":
            if value != "restore" and not isinstance(value, list):
                raise ValueError("actingCues 必须为列表或 'restore'")
        elif key in ("preGap", "postGap"):
            result[key] = _number(value, key, 0, 5)
        elif key == "hideDialogue":
            if not isinstance(value, bool):
                raise ValueError("hideDialogue 必须为布尔值")
        elif not isinstance(value, str) or len(value) > (5000 if key in ("text", "translation", "actingNotes", "fishText") else 200):
            raise ValueError("字段类型错误或文本过长：" + key)
        elif key == "emotion" and value not in EMOTIONS:
            raise ValueError("未知表情：" + value)
        elif key == "voiceStyle" and value not in VOICE_STYLES:
            raise ValueError("未知配音语气：" + value)
        elif key == "eyeDirection" and value not in {"auto", "front", "left", "right"}:
            raise ValueError("无效视线方向")
    return result


def _replan(line, caption_project=None):
    from speech_runtime import interpreter
    worker = interpreter(core.ROOT)
    try:
        payload = {**line, "captionProject": caption_project} if caption_project else line
        result = subprocess.run([str(worker), "-B", str(core.ROOT / "caption_timing_worker.py")],
                                input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                                capture_output=True, timeout=60, cwd=core.ROOT,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        if result.returncode:
            return "failed"
        planned = json.loads(result.stdout.decode("utf-8"))
        line["captionCues"] = planned["captionCues"]
        if planned.get("captionAlignment"):
            line["captionAlignment"] = planned["captionAlignment"]
        return planned.get("status", "ready")
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        return "failed"


def _edit_line(item, fields, si, *, replan=True, caption_project=None):
    changes = []
    for key, value in fields.items():
        before = item.get(key, SHEET_DEFAULTS.get(key))
        if before == value:
            continue
        if key == "text" and _audio(item) and "audioText" not in item:
            item["audioText"] = item.get("text", "")
        if key == "voiceStyle" and _audio(item) and "audioVoiceStyle" not in item:
            item["audioVoiceStyle"] = item.get("voiceStyle", "auto")
        if key == "fishText" and _audio(item) and "audioFishText" not in item:
            item["audioFishText"] = item.get("fishText") or (item.get("fishTake") or {}).get("request", "")
        changes.append({"line": item["id"], "scene": si, "field": key, "before": before, "after": value})
        item[key] = value
        for path in list(item.get('fieldSources', {})):
            if path == key or path.startswith(key+'.'):
                item['fieldSources'].pop(path)
    extra = {}
    if any(c["field"] == "postGap" for c in changes) and item.get("audioDuration") is not None:
        item["duration"] = float(item["audioDuration"]) + item["postGap"]
    if any(c["field"] == "translation" for c in changes):
        item.pop("captionCues", None)
        item.pop("captionAlignment", None)
        if not replan:
            extra["captionReplan"] = "pending"
        elif caption_project:
            extra["captionReplan"] = _replan(item, caption_project)
        else:
            extra["captionReplan"] = _replan(item)
    return changes, extra


def _restore_acting_cues(archived_cues, item):
    """按当前字幕页校验归档的 actingCues，越界或重复页下标的条目丢弃并报告。"""
    pages = item.get("captionCues") or []
    restored, dropped, seen = [], [], set()
    for raw_cue in archived_cues or []:
        if not isinstance(raw_cue, dict):
            dropped.append({"cue": copy.deepcopy(raw_cue), "reason": "归档条目格式无效"})
            continue
        index = raw_cue.get("cue")
        if type(index) is not int or not 0 <= index < len(pages):
            dropped.append({"cue": copy.deepcopy(raw_cue),
                            "reason": f"字幕页下标 {index} 越界（当前共 {len(pages)} 页）"})
            continue
        if index in seen:
            dropped.append({"cue": copy.deepcopy(raw_cue),
                            "reason": f"字幕页下标 {index} 重复"})
            continue
        seen.add(index)
        restored.append(copy.deepcopy(raw_cue))
    return sorted(restored, key=lambda c: c["cue"]), dropped


def patch(project, line, fields, by="codex", note=""):
    values = _fields(fields)

    def edit(p, source):
        si, _, item = _locate(p, line)
        text_before = item.get("text", "")
        trans_before = item.get("translation", "")
        pages_before = copy.deepcopy(item.get("captionCues") or [])
        cues_before = copy.deepcopy(item.get("actingCues") or [])
        was_invalidated = bool(item.get("cuesInvalidated"))
        normalized = copy.deepcopy(values)
        restore_mode = normalized.get("actingCues") == "restore"
        explicit_cues = "actingCues" in normalized and not restore_mode
        deferred_cues = None
        if restore_mode:
            normalized.pop("actingCues")
        if "fishText" in normalized:
            from emotion_tags import validate_fish_text, FishTextError, text_families
            issues = validate_fish_text({**item, **normalized}, normalized["fishText"])
            if issues:
                raise FishTextError(issues)
            normalized.update(fishTextBy=by, fishFamily=text_families(normalized["fishText"])[0], fishTextWhy=note)
        if explicit_cues:
            if "translation" in normalized:
                deferred_cues = normalized.pop("actingCues")
            else:
                normalized["actingCues"] = normalize_acting_cues(normalized["actingCues"], item, p["scenes"][si])
        caption_project = p["id"] if p.get("captionAlgorithm") == "v9" else None
        changes, extra = _edit_line(item, normalized, si, caption_project=caption_project)
        if deferred_cues is not None:
            cleaned_cues = normalize_acting_cues(deferred_cues, item, p["scenes"][si])
            cue_changes, _ = _edit_line(item, {"actingCues": cleaned_cues}, si, replan=False)
            changes.extend(cue_changes)
        if restore_mode:
            archived = item.get("actingCuesArchived")
            if not isinstance(archived, dict) or not archived.get("cues"):
                raise ValueError("没有可恢复的已归档 actingCues")
            restored, dropped = _restore_acting_cues(archived["cues"], item)
            before_val = item.get("actingCues", [])
            if before_val != restored:
                changes.append({"line": item["id"], "scene": si, "field": "actingCues",
                                "before": before_val, "after": restored})
            item["actingCues"] = restored
            if item.pop("cuesInvalidated", None):
                changes.append({"line": item["id"], "scene": si, "field": "cuesInvalidated",
                                "before": True, "after": False})
            extra["restoredActingCues"] = restored
            extra["droppedActingCues"] = dropped
        elif explicit_cues:
            if was_invalidated:
                item.pop("cuesInvalidated", None)
                changes.append({"line": item["id"], "scene": si, "field": "cuesInvalidated",
                                "before": True, "after": False})
        elif any(c["field"] in ("text", "translation") for c in changes) and cues_before:
            if not should_preserve_cues(text_before, item.get("text", ""), trans_before, item.get("translation", ""),
                                        pages_before, item.get("captionCues") or []):
                archive = {
                    "cues": cues_before,
                    "reason": "text-or-translation-changed",
                    "at": _now(),
                    "by": by,
                    "textBefore": text_before,
                    "translationBefore": trans_before,
                }
                item["actingCuesArchived"] = archive
                item["actingCues"] = []
                item["cuesInvalidated"] = True
                changes.append({"line": item["id"], "scene": si, "field": "actingCues",
                                "before": cues_before, "after": []})
                changes.append({"line": item["id"], "scene": si, "field": "cuesInvalidated",
                                "before": was_invalidated, "after": True})
                extra["cuesInvalidated"] = True
        if source and any(c["field"] in ("text", "fishText") for c in changes):
            try:
                ssi, _, original = _locate(source, line)
            except ValueError:
                pass
            else:
                sync = {k: item[k] for k in ("text", "fishText", "fishTextBy", "fishTextWhy", "fishFamily") if k in normalized}
                if "fishText" in sync:
                    issues = validate_fish_text({**original, **sync}, sync["fishText"])
                    if issues:
                        raise FishTextError(issues)
                extra["_sourceChanges"] = _edit_line(original, sync, ssi)[0]
                extra["sourceSynced"] = source["id"]
        return changes, extra

    result = _mutate(project, edit, by=by, note=note, line=line)
    return {"row": line_detail(project, line)["row"], "revision": result["revision"],
            **{key: result[key] for key in ("captionReplan", "sourceSynced", "cuesInvalidated",
                                            "restoredActingCues", "droppedActingCues") if key in result}}


def recaption(project, lines=None, dry_run=False, by="codex"):
    from caption_v9 import VERSION, caption_plan

    _by(by)
    selected = set(lines or ())

    def edit(p, source):
        found = set()
        changes, preview = [], []
        stats = dict(voiced=0, voiceless=0, unvoiced=0, pagesBefore=0, pagesAfter=0, changed=0, preview=preview,
                     algorithmChanged=p.get("captionAlgorithm") != "v9")
        for si, scene in enumerate(p["scenes"]):
            for line in scene["lines"]:
                lid = line["id"]
                if selected and lid not in selected:
                    continue
                found.add(lid)
                silent = is_voiceless(p, line)
                if not silent and not _audio(line):
                    stats["unvoiced"] += 1
                    continue
                before = line.get("captionCues") or []
                previous = line.get("captionAlignment") or {}
                after, alignment = caption_plan(line, voiceless=silent)
                stats["voiceless" if silent else "voiced"] += 1
                stats["pagesBefore"] += len(before)
                stats["pagesAfter"] += len(after)
                if before == after and previous == alignment and line.get("captionProject") == p["id"]:
                    continue
                if len(preview) < 30 and dry_run:
                    preview.append({"line": lid, "before": before, "after": after})
                stats["changed"] += 1
                changes.append({"line": lid, "scene": si, "field": "captionCues",
                                "before": {"pages": len(before), "version": previous.get("version")},
                                "after": {"pages": len(after), "version": VERSION}})
                # Older workbench processes pass only the line to the worker.
                # Carry the owning project ID so the worker can read its live switch.
                line.update(captionCues=after, captionAlignment=alignment, captionProject=p["id"])
        if selected - found:
            raise ValueError("找不到台词：" + "、".join(sorted(selected - found)))
        if stats["algorithmChanged"]:
            changes.insert(0, {"field": "captionAlgorithm", "before": p.get("captionAlgorithm"), "after": "v9"})
            p["captionAlgorithm"] = "v9"
        return changes, {"stats": stats}

    if dry_run:
        with LOCK:
            _, extra = edit(_load(project), None)
        return {"project": project, "dryRun": True, "revision": None, **extra["stats"]}
    result = _mutate(project, edit, by=by, action="recaption", note="字幕分页与时序 v9")
    return {"project": project, "dryRun": False, "revision": (result["revision"] or {}).get("id"),
            **result["stats"]}


def add_finding(project, severity="warn", code="manual", message="", line=None, scene=None, by="codex"):
    _by(by)
    if severity not in {"error", "warn", "info"}:
        raise ValueError("severity 必须为 error/warn/info")
    if not isinstance(code, str) or not code or len(code) > 100 or not isinstance(message, str) or not message or len(message) > 5000:
        raise ValueError("问题代码和描述不能为空或过长")
    with LOCK:
        p = _load(project)
        if line:
            actual, _, _ = _locate(p, line)
            if scene is not None and scene != actual:
                raise ValueError("台词与场景不匹配")
            scene = actual
        if scene is not None and (type(scene) is not int or not 0 <= scene < len(p["scenes"])):
            raise ValueError("场景序号无效（从 0 开始）")
        path = _folder(project) / "findings.json"
        data = core.read_json(path, {"checkedAt": None, "items": []})
        finding = {"id": "f-" + uuid.uuid4().hex[:12], "severity": severity, "code": code,
                   "line": line, "scene": scene, "message": message, "by": by, "at": _now()}
        data["items"].append(finding)
        core.atomic_json(path, data)
        _record(project, "finding-add", by, line, scene, None, finding)
        return {"findings": data["items"]}


def remove_finding(project, finding, by="codex"):
    _by(by)
    with LOCK:
        _load(project)
        path = _folder(project) / "findings.json"
        data = core.read_json(path, {"checkedAt": None, "items": []})
        before = next((f for f in data["items"] if f["id"] == finding), None)
        if before is None:
            raise ValueError("找不到问题：" + finding)
        data["items"] = [f for f in data["items"] if f["id"] != finding]
        core.atomic_json(path, data)
        _record(project, "finding-remove", by, before.get("line"), before.get("scene"), before, None)
        return {"findings": data["items"]}


def rollback(project, revision, by="codex"):
    def edit(p, source):
        record = next((r for r in core.read_json(_folder(project) / "revisions.json", []) if r["id"] == revision), None)
        if record is None:
            raise ValueError("找不到修订：" + str(revision))
        backup = core.contained(core.WORK / "history" / project,
                                Path(core.ROOT / record["backup"]).resolve())
        restored = core.read_json(backup)
        if not restored or restored.get("id") != project:
            raise ValueError("修订快照无效")
        related = [c for c in record["changes"] if c.get("project")]
        inverse = []
        verified = set()
        for change in related:
            if source is None or change["project"] != source.get("id"):
                raise ValueError("来源工程回退冲突：来源工程不存在或已改变")
            try:
                si, _, item = _locate(source, change["line"])
            except ValueError:
                raise ValueError("来源工程回退冲突：台词已被删除") from None
            if change["line"] not in verified:
                if change.get("lineAfterHash") and hashlib.sha256(json.dumps(item, sort_keys=True, ensure_ascii=False).encode()).hexdigest() != change["lineAfterHash"]:
                    raise ValueError("来源工程回退冲突：" + change["line"] + " 已被其他操作修改")
                verified.add(change["line"])
            key = change["field"]
            if item.get(key) != change["after"] or (key in item) != change.get("hadAfter", True):
                raise ValueError("来源工程回退冲突：" + change["line"] + " 的 " + key + " 已被其他操作修改")
            inverse.append({"line": change["line"], "scene": si, "field": key,
                            "before": item.get(key), "after": change["before"]})
            if change.get("hadBefore", True):
                item[key] = copy.deepcopy(change["before"])
            else:
                item.pop(key, None)
        p.clear()
        p.update(restored)
        return [{"field": "project", "before": "current", "after": revision}], {"_sourceChanges": inverse}

    result = _mutate(project, edit, by=by, action="rollback", note="回退至 " + revision)
    return {"project": table(project)["project"], "revision": result["revision"]}


def project_save_conflict(incoming, disk=None):
    """Protect edits made after an old workbench tab last loaded its project."""
    if not isinstance(incoming, dict):
        raise ValueError("工程格式错误")
    identity = core.safe_id(incoming.get("id"))
    disk = core.read_json(_path(identity)) if disk is None else disk
    when = _timestamp(incoming.get("updatedAt"))
    if not disk or _timestamp(disk.get("updatedAt")) <= when:
        return False
    return any(e.get("action") in WRITE_ACTIONS and _timestamp(e.get("at")) > when
               for e in log(identity)["items"])


def _exists(url):
    try:
        return bool(url) and core.asset_path(url).is_file()
    except (ValueError, TypeError):
        return False


def _visible(text):
    return len(re.sub(r"\s", "", str(text)))


def check(project, by="check", *, stage_state=False, background_map=None, max_visible=4, persist=True):
    _by(by)
    with LOCK:
        for attempt in range(2):
            stamp = _stamp(_path(project))
            p = _load(project)
            view = table(project)
            at = _now()
            items = []

            def finding(code, message, severity="warn", line=None, scene=None, **extra):
                key = json.dumps([code, line, scene, message], ensure_ascii=False)
                items.append({"id": "f-" + hashlib.sha1(key.encode()).hexdigest()[:12],
                              "severity": severity, "code": code, "line": line, "scene": scene,
                              "message": message, "by": "check", "at": at, **extra})

            outfits_by_id = {o["id"]: o for o in core.catalog()["outfits"]}
            anim_cache = {}
            scene_outfits = {}
            for si, scene in enumerate(p["scenes"]):
                cast_map = {}
                for member in scene.get("cast", []):
                    who = member.get("character", member.get("idol"))
                    if who:
                        cast_map[who] = None if member.get("type") == "silhouette" else member.get("outfit")
                scene_outfits[si] = cast_map

            previous = None
            for row in view["lines"]:
                lid, si = row["id"], row["sceneIndex"]
                _, _, raw = _locate(p, lid)
                if is_voiceless(p, raw) or ((raw.get("silentLine") or (raw.get("skipTts") and p.get("stylePreset")=="narcissuu")) and not row["audio"]):  # 2026-12-10 无声卡（silentLine）不算缺录音；12-14 不再要求同时写 skipTts
                    pass
                elif not row["audio"]:
                    finding("audio-missing", "没有录音", "error", lid, si)
                elif not _exists(row["audio"]):
                    finding("audio-file-missing", "录音指向的文件不存在", "error", lid, si)
                if row["audit"] is not None and row["audit"].get("passed") is False:
                    finding("audit-failed", "自检未过：" + ", ".join(str(x) for x in row["audit"].get("issues") or []), "error", lid, si)
                if row["state"] == "stale":
                    finding("audio-stale", "文本或配音语气已改，需要重录", "error", lid, si)
                if raw.get("cuesInvalidated"):
                    archived = raw.get("actingCuesArchived") or {}
                    count = len(archived.get("cues") or [])
                    finding("cues-invalidated",
                            f"台词或字幕已改，原有 {count} 条句内演出区间已作废归档，请重写或确认沿用",
                            "warn", lid, si, archivedCount=count)
                # 追踪当前句的角色衣装，检测动作/表情缺失（走 catalog + 文件签名缓存，不逐句读盘）
                speaker = raw.get("speaker")
                cast_map = scene_outfits[si]
                if isinstance(raw.get("actorCues"), list):
                    for ac in raw["actorCues"]:
                        if isinstance(ac, dict) and ac.get("outfit"):
                            who = ac.get("character", ac.get("who"))
                            if who:
                                cast_map[who] = ac["outfit"]
                outfit_id = cast_map.get(speaker)
                if isinstance(raw.get("activeCast"), list):
                    active_member = next((c for c in raw["activeCast"]
                                          if c.get("character", c.get("idol")) == speaker), None)
                    if active_member is not None:
                        outfit_id = None if active_member.get("type") == "silhouette" else active_member.get("outfit")
                if outfit_id:
                    anim_info = get_outfit_animations(outfit_id, outfits_by_id, anim_cache)
                    missing = check_line_outfit_actions(raw, outfit_id, anim_info)
                    if missing:
                        names = list(dict.fromkeys(m["name"] for m in missing))
                        suggestions = list(dict.fromkeys(s for m in missing for s in m["suggestions"]))
                        detail = "、".join(f"{m['field']}={m['name']}" for m in missing)
                        suggest_text = "、".join(suggestions) if suggestions else "无可用替代"
                        finding("outfit-missing-action",
                                f"衣装 {outfit_id} 缺少动作：{detail}；建议改用：{suggest_text}",
                                "warn", lid, si, outfit=outfit_id, missing=missing,
                                missingNames=names, suggestions=suggestions)
                limit = p.get("dialogueStyle", {}).get("maxChars", 25) if p.get("stylePreset") == "narcissuu" else 17
                if p.get("stylePreset")=="narcissuu" and "pageMaxChars" in p.get("dialogueStyle",{}):
                    limit=p["dialogueStyle"]["pageMaxChars"]
                for number, cue in enumerate(row["cues"], 1):
                    if _visible(cue["text"]) > limit:
                        finding("caption-too-long", f"字幕第 {number} 页超过 {limit} 个可见字", "warn", lid, si)
                if _visible(row["text"]) > 60:
                    finding("line-too-long", "一句超过 60 字（台本层面，交写手）", "info", lid, si)
                if any(_visible(part) > 30 for part in re.split(r"[。、，,.！？!?；;：:…\n]", row["text"])):
                    finding("phrase-too-long", "两个标点间超过 30 字（台本层面，交写手）", "info", lid, si)
                rate = (row["audit"] or {}).get("moraPerSecond")
                if isinstance(rate, (int, float)) and (rate < 3.2 or rate > 7.5):
                    finding("speech-rate", f"语速明显离群 {rate:g} mora/s（<3.2 或 >7.5），目标 4.6", "warn", lid, si)
                if previous and previous["speaker"] != row["speaker"] and row["preGap"] == 0 and row["text"].strip():
                    finding("speaker-gap", "换人处 preGap 为 0", "info", lid, si)
                previous = row
            for si, scene in enumerate(p["scenes"]):
                if "edSequence" in scene:
                    try:
                        core.validate_ed_sequence(scene["edSequence"])
                    except (ValueError, OSError) as error:
                        finding("ed-sequence-invalid", str(error), "error", scene=si)
                if (scene["lines"] or "edSequence" not in scene) and not _exists(scene.get("background")):
                    finding("background-missing", "背景文件不存在", "error", scene=si)
                if scene.get("bgm") and not _exists(scene["bgm"]):
                    finding("music-missing", "BGM 文件不存在", "error", scene=si)
                for key in ("musicCues", "soundCues"):
                    for cue in scene.get(key, []):
                        if key == "musicCues" and cue.get("musicMuted") and not cue.get("url"):
                            continue  # 停乐 cue 没有音频
                        if not _exists(cue.get("url")):
                            finding("cue-missing", key + " 指向不存在的音频：" + str(cue.get("url", "")),
                                    "error", cue.get("lineId"), si)
            if view["project"]["film"] and view["project"]["film"]["stale"]:
                finding("film-stale", "成片早于工程修改", "info")
            if view["project"]["film"] and view["project"]["film"].get("name"):
                import media_qa
                qa_path = media_qa.sidecar_path(core.contained(core.OUTPUTS, view["project"]["film"]["name"]))
                qa_data = core.read_json(qa_path)
                if isinstance(qa_data, dict) and qa_data.get("passed") is False:
                    summary = "；".join(
                        str(x.get("message") or x.get("code") or x) if isinstance(x, dict) else str(x)
                        for x in (qa_data.get("issues") or [])[:5]
                    ) or str(qa_data.get("error") or "质检未通过")
                    finding("media-qa-failed", f"成片质检未通过（{view['project']['film']['name']}）：{summary}", "warn")
            stats = view["stats"]
            deviations = []
            for scene in view["scenes"]:
                rates = [(r["audit"] or {}).get("moraPerSecond") for r in view["lines"] if r["sceneIndex"] == scene["index"]]
                rates = [r for r in rates if isinstance(r, (int, float))]
                median = statistics.median(rates) if rates else None
                if median is not None and not 3.6 <= median <= 5.8:
                    deviations.append(f"s{scene['index']}={median:.2f}")
            finding("rhythm-summary", f"全片 medianMoraPerSecond={stats['medianMoraPerSecond']}（目标 4.6）；"
                    f"每场偏离 3.6–5.8：{', '.join(deviations) or '无'}；"
                    f"medianPause={stats['medianPause']} s（句间静音，目标 0.9）", "info")
            from director_tools import check_direction
            check_direction(p, finding)
            from emotion_tools import check_emotions
            check_emotions(p, finding)
            stage_issues = []
            legacy = core.CONFIG.get("legacy_projects", {})
            stage_check = (stage_state or p.get("strictStageState") or project in legacy.get("reviewStageState", ())
                    or any("activeCast" in scene or any("activeCast" in line for line in scene["lines"])
                           for scene in p["scenes"]))
            if stage_check or any("itemEvents" in s or any(l.get("itemPopup") for l in s["lines"]) for s in p["scenes"]):
                from stage_state_validator import project_issues, validate_item_events
                stage_issues = (project_issues(p, background_map=background_map, max_visible=max_visible,
                                               include_warnings=True) if stage_check else validate_item_events(p))
                indices = {scene["id"]: index for index, scene in enumerate(p["scenes"])}
                for issue in stage_issues:
                    severity = "warn" if issue.get("severity") == "warning" else "error"
                    finding(issue["code"], issue["message"], severity, issue.get("line_id"), indices[issue["scene_id"]])
            if _stamp(_path(project)) != stamp:
                if attempt == 0:
                    continue
                raise ValueError("工程被其他进程修改，请重试检查")
            path = _folder(project) / "findings.json"
            kept = [f for f in core.read_json(path, {"items": []})["items"] if f.get("by") != "check"]
            if persist and project not in legacy.get("reviewReadOnlyChecks", ()):
                core.atomic_json(path, {"checkedAt": at, "items": kept + items})
                _record(project, "check", by, after={"findings": len(items)})
            return {"findings": kept + items, "stats": _stats(view["lines"], kept + items),
                    "stageStateErrors": sum(i.get("severity") != "warning" for i in stage_issues)}


def _precheck_item(item):
    entry = {
        "code": item["code"],
        "line": item.get("line"),
        "scene": item.get("scene"),
        "message": item["message"],
    }
    for key in ("outfit", "missing", "missingNames", "suggestions", "archivedCount"):
        if key in item:
            entry[key] = copy.deepcopy(item[key])
    return entry


def export_precheck(project):
    """导出前只读预检：汇总阻断项与警告，不修改工程或旁路文件。"""
    checked = check(project, by="check", persist=False)
    blockers, warnings = [], []
    for item in checked["findings"]:
        code = item.get("code", "")
        severity = item.get("severity", "info")
        if code in ("cues-invalidated", "outfit-missing-action"):
            blockers.append(_precheck_item(item))
        elif severity == "error" and not code.startswith("media-qa"):
            blockers.append(_precheck_item(item))
        elif severity == "warn" or (severity == "error" and code.startswith("media-qa")):
            warnings.append(_precheck_item(item))
    return {"ok": not blockers, "project": core.safe_id(project),
            "blockers": blockers, "warnings": warnings}


def sheet(project, scene=None):
    with LOCK:
        p = _load(project)
        if scene is not None and (type(scene) is not int or not 0 <= scene < len(p["scenes"])):
            raise ValueError("场景序号无效（从 0 开始）")
        result = {"version": 1, "project": project, "updatedAt": p.get("updatedAt"), "scenes": [],
                  "base": {"lines": {}, "scenes": {}}}
        for si, source in enumerate(p["scenes"]):
            if scene is not None and si != scene:
                continue
            item = {"index": si, "id": source["id"], "name": source.get("name", ""),
                    **{k: copy.deepcopy(source.get(k, v)) for k, v in SCENE_DEFAULTS.items()}, "lines": []}
            result["base"]["scenes"][source["id"]] = {k: copy.deepcopy(item[k]) for k in SCENE_DEFAULTS}
            for line in source["lines"]:
                row = {k: line.get(k, "") for k in ("id", "speaker", "text", "translation")}
                row.update({k: copy.deepcopy(line.get(k, v)) for k, v in SHEET_DEFAULTS.items()})
                item["lines"].append(row)
                result["base"]["lines"][line["id"]] = {k: row[k] for k in SHEET_DEFAULTS}
            result["scenes"].append(item)
        return result


def _scene_fields(fields, scene):
    result = copy.deepcopy(fields)
    audio_suffixes = {".wav", ".mp3", ".ogg", ".flac", ".m4a", ".opus", ".aac"}

    def audio(url):
        if not isinstance(url, str):
            raise ValueError("音频 url 必须为字符串")
        path = core.asset_path(url)
        if path.suffix.lower() not in audio_suffixes or not path.is_file():
            raise ValueError("音频文件不存在或类型错误：" + url)

    for key, value in result.items():
        if key in core.PERFORMANCE_FIELDS:
            core.validate_performance_fields({key: value})
        elif key == 'musicMuted':
            if not isinstance(value, bool): raise ValueError('musicMuted 必须为布尔值')
        elif key == "musicReason":
            if not isinstance(value, str) or len(value) > 5000:
                raise ValueError("musicReason 必须为不超过 5000 字的文本")
        elif key == "bgm":
            if value:
                audio(value)
            elif value != "":
                raise ValueError("bgm 应为本机音频 URL 或空字符串")
        elif key == "bgmVolume":
            result[key] = _number(value, key, 0, 1)
        elif key in ("musicCues", "soundCues"):
            if not isinstance(value, list) or len(value) > 1000:
                raise ValueError("音频 cue 应为不超过 1000 条的列表")
            ids = {line["id"] for line in scene["lines"]}
            for cue in value:
                if not isinstance(cue, dict):
                    raise ValueError("音频 cue 必须为对象")
                if cue.get("soundId") and not cue.get("url"):
                    from director_tools import resolve_sound
                    cue["url"] = resolve_sound(cue["soundId"])["url"]
                if not (key == 'musicCues' and (cue.get('musicMuted') or cue.get('url') == '')):
                    audio(cue.get("url"))
                if cue.get("lineId") is not None and cue["lineId"] not in ids:
                    raise ValueError("音频 cue 的 lineId 不在本场")
                anchor = cue.get("anchor") if key == "soundCues" else None
                if anchor not in (None, "line-start", "speech-end", "scene"):
                    raise ValueError("未知音效锚点")
                if anchor in ("speech-end", "line-start") and cue.get("lineId") is None:
                    raise ValueError("音效锚点需要本场 lineId")
                if isinstance(cue.get("offset"), dict):
                    line = next((l for l in scene["lines"] if l["id"] == cue.get("lineId")), None)
                    if line is None or set(cue["offset"]) != {"word"}:
                        raise ValueError("词语定位需要本场 lineId 和 offset: {word: …}")
                    cue["offset"] = word_time(line, cue["offset"]["word"])
                for field in ("at", "start", "end", "offset", "duration", "fadeIn", "fadeOut", "maxSeconds"):
                    if field in cue:
                        minimum = -5 if field == "offset" and anchor == "line-start" else 0
                        _number(cue[field], field, minimum, 7200)
                if "volume" in cue:
                    _number(cue["volume"], "volume", 0, 2)
        else:
            raise ValueError("不允许修改场景字段：" + key)
    return result


def _sheet_edit(p, document):
    if document.get("version") != 1 or not isinstance(document.get("scenes"), list):
        raise ValueError("导演表格式无效")
    base = document.get("base", {})
    changes = []
    seen_scenes, seen_lines = set(), set()
    for submitted in document["scenes"]:
        si = submitted.get("index")
        if type(si) is not int or not 0 <= si < len(p["scenes"]) or si in seen_scenes:
            raise ValueError("导演表场景序号无效或重复")
        seen_scenes.add(si)
        scene = p["scenes"][si]
        if submitted.get("id") != scene["id"]:
            raise ValueError("导演表场景 ID 与工程不匹配")
        unknown = set(submitted) - {"index", "id", "name", "lines", *SCENE_DEFAULTS}
        if unknown:
            raise ValueError("不允许修改场景字段：" + ", ".join(sorted(unknown)))
        pending = {}
        for key, default in SCENE_DEFAULTS.items():
            if key not in submitted:
                continue
            current = scene.get(key, default)
            original = base.get("scenes", {}).get(scene["id"], {}).get(key, current)
            if submitted[key] == original or submitted[key] == current:
                continue
            proposed = _scene_fields({key: submitted[key]}, scene)[key]
            if proposed == current:
                continue
            if current != original:
                raise ValueError("导演表已过期，场景字段被修改：" + key)
            pending[key] = proposed
        for key, value in pending.items():
            changes.append({"scene": si, "field": key, "before": scene.get(key, SCENE_DEFAULTS[key]), "after": value})
            scene[key] = value
            for path in list(scene.get('fieldSources', {})):
                if path == key or path.startswith(key+'.'):
                    scene['fieldSources'].pop(path)
        for row in submitted.get("lines", []):
            lid = row.get("id")
            if lid in seen_lines:
                raise ValueError("导演表台词 ID 重复")
            seen_lines.add(lid)
            actual, _, line = _locate(p, lid)
            if actual != si:
                raise ValueError("台词不属于导演表中的场景")
            unknown = set(row) - {"id", "speaker", "text", "translation", *SHEET_DEFAULTS}
            if unknown:
                raise ValueError("不允许修改字段：" + ", ".join(sorted(unknown)))
            for key in ("speaker", "text", "translation"):
                if row.get(key) != line.get(key, ""):
                    raise ValueError("导演表只读字段已改变或原工程已更新：" + key)
            pending = {}
            for key, default in SHEET_DEFAULTS.items():
                if key not in row:
                    continue
                current = line.get(key, default)
                original = base.get("lines", {}).get(lid, {}).get(key, current)
                if row[key] == original or row[key] == current:
                    continue
                proposed = normalize_acting_cues(row[key], line, scene) if key == "actingCues" else row[key]
                if proposed == current:
                    continue
                if current != original:
                    raise ValueError("导演表已过期，台词字段被修改：" + key)
                pending[key] = proposed
            if pending:
                pending = _fields(pending)
                if "actingCues" in pending:
                    pending["actingCues"] = normalize_acting_cues(pending["actingCues"], line, scene)
                changes.extend(_edit_line(line, pending, si, replan=False)[0])
                if "actingCues" in pending and line.pop("cuesInvalidated", None):
                    changes.append({"line": lid, "scene": si, "field": "cuesInvalidated",
                                    "before": True, "after": False})
    return changes


def apply(document, dry_run=False, by="codex"):
    _by(by)
    if not isinstance(document, dict):
        raise ValueError("导演表必须为 JSON 对象")
    identity = core.safe_id(document.get("project"))
    if dry_run:
        with LOCK:
            p = _load(identity)
            changes = _sheet_edit(p, document)
            core.validate_project(p)
            return {"project": identity, "dryRun": True, "changes": changes, "revision": None}

    def edit(p, source):
        return _sheet_edit(p, document), {}

    result = _mutate(identity, edit, by=by, action="apply", note="导演表批量修改")
    return {"project": identity, "dryRun": False, "changes": result["changes"], "revision": result["revision"]}


def _md(value):
    return str(value if value is not None else "").replace("|", "\\|").replace("\r", "").replace("\n", "<br>")


def _issues(row, findings):
    issues = list((row.get("audit") or {}).get("issues") or [])
    issues.extend(f["code"] for f in findings if f.get("line") == row["id"])
    if row["state"] in ("missing", "stale"):
        issues.append(row["state"])
    return "; ".join(dict.fromkeys(issues))


def _csv(rows, columns):
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def _script(project):
    """Use normal script notation plus a comment retaining exact sentence boundaries.

    parse_bilingual returns phase paragraphs, not individual production lines. The
    comment stores only their lengths/positions (and silent staging rows); text is
    recovered from the parser output and compared sentence by sentence below.
    """
    from director import parse_bilingual, phases

    names = {key: value["name"] for key, value in _speakers().items()}
    parts = ["**【序幕：" + project.get("title", project["id"]) + "】**", ""]
    mapping = []
    expected = []
    branch_count = 0
    prologue_count = epilogue_count = 0
    ending = False
    for si, scene in enumerate(project["scenes"]):
        if "尾声" in scene.get("name", "") and not ending:
            parts.extend(["**【尾声：" + scene["name"].replace("尾声：", "") + "】**", ""])
            ending = True
        if scene.get("parallelBranch"):
            if ending:
                raise ValueError("尾声之后不能再放平行线")
            for speaker, spoken in groupby(scene["lines"], key=lambda line: line.get("speaker", "narrator")):
                spoken = list(spoken)
                groups = [list(lines) for _, lines in groupby(spoken, key=lambda line: line.get("phase", 0))]
                branch_count += 1
                paragraphs_ja, paragraphs_zh, phase_map = [], [], []
                for group in groups:
                    active = [l for l in group if l.get("text") or l.get("translation")]
                    paragraphs_ja.append("".join(l.get("text", "") for l in active))
                    paragraphs_zh.append("".join(l.get("translation", "") for l in active))
                    phase_map.append([{"id": l["id"], "speaker": speaker, "ja": len(l.get("text", "")),
                                       "zh": len(l.get("translation", "")), "silent": not bool(l.get("text") or l.get("translation"))}
                                      for l in group])
                parts.extend([f"- **{(branch_count - 1) % 99 + 1:02}. {names.get(speaker, speaker)}**",
                              "  - *（立绘状态：" + str(scene.get("stagingNotes", "")) + "）*",
                              "  - **【日语语音台本】** " + "  `[…]` ".join(paragraphs_ja),
                              "  - **【中文原文对照】** " + "  `[…]` ".join(paragraphs_zh), ""])
                mapping.append({"kind": "branch", "index": branch_count - 1, "phases": phase_map})
                expected.extend((l["id"], speaker, l.get("text", ""), l.get("translation", "")) for l in spoken)
        else:
            # Non-branch rows can appear before the first branch or in the epilogue.
            # A prologue block resets the parser after a branch if necessary.
            if branch_count and not ending:
                parts.extend(["**【尾声：" + scene.get("name", "补充对话") + "】**", ""])
                ending = True
            for line in scene["lines"]:
                expected.append((line["id"], line["speaker"], line.get("text", ""), line.get("translation", "")))
                if not line.get("text") and not line.get("translation"):
                    mapping.append({"kind": "silent", "id": line["id"], "speaker": line["speaker"]})
                    continue
                kind = "epilogue" if ending else "prologue"
                number = epilogue_count if ending else prologue_count
                mapping.append({"kind": kind, "index": number, "id": line["id"]})
                if ending:
                    epilogue_count += 1
                else:
                    prologue_count += 1
                parts.extend(["- **" + names.get(line["speaker"], line["speaker"]) + "（日语语音）**：「" + line.get("text", "") + "」",
                              "  - **【中文对照】**：「" + line.get("translation", "") + "」", ""])
    text = "<!-- gws-line-map " + json.dumps(mapping, ensure_ascii=False) + " -->\n\n" + "\n".join(parts)
    return text, expected


def _script_round_trip(path, expected):
    from director import parse_bilingual, phases

    text = path.read_text("utf-8")
    mapping = json.loads(text.split("<!-- gws-line-map ", 1)[1].split(" -->", 1)[0])
    try:
        parsed = parse_bilingual(text)
    except ValueError as exc:
        return {"lines": len(expected), "mismatches": len(expected), "details": [{"error": str(exc)}]}
    restored = []
    for item in mapping:
        if item["kind"] == "silent":
            restored.append((item["id"], item["speaker"], "", ""))
        elif item["kind"] == "branch":
            record = parsed["branches"][item["index"]]
            ja, zh = phases(record["ja"]), phases(record["zh"])
            for pi, lines in enumerate(item["phases"]):
                a = ja[pi] if pi < len(ja) else ""
                b = zh[pi] if pi < len(zh) else ""
                x = y = 0
                for line in lines:
                    restored.append((line["id"], record["speaker"], a[x:x + line["ja"]], b[y:y + line["zh"]]))
                    x += line["ja"]
                    y += line["zh"]
                if x != len(a) or y != len(b):
                    restored.append(("unexpected-phase-tail", record["speaker"], a[x:], b[y:]))
        else:
            record = parsed[item["kind"]][item["index"]]
            restored.append((item["id"], record["speaker"], record["ja"], record["zh"]))
    details = []
    for index in range(max(len(expected), len(restored))):
        before = expected[index] if index < len(expected) else None
        after = restored[index] if index < len(restored) else None
        if before != after:
            details.append({"n": index + 1, "expected": before, "actual": after})
    return {"lines": len(expected), "mismatches": len(details), **({"details": details} if details else {})}


def export(project, kinds=None, by="codex"):
    _by(by)
    kinds = list(dict.fromkeys(kinds if kinds is not None else ("table", "review", "srt", "script", "chapters")))
    if set(kinds) - {"table", "review", "srt", "script", "chapters", "audio", "zip"}:
        raise ValueError("未知导出类型")
    with LOCK:
        p = _load(project)
        view = table(project)
        folder = core.OUTPUTS / "export" / project
        folder.mkdir(parents=True, exist_ok=True)
        written = []
        extra = {}

        def write(name, value, encoding="utf-8"):
            path = core.contained(folder, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(value, encoding=encoding)
            written.append(path)

        if "table" in kinds:
            columns = ["n", "scene", "speaker", "text", "translation", "start", "duration", "state", "issues", "verdict", "note", "audio"]
            rows = []
            for row in view["lines"]:
                rows.append({**row, "scene": row["sceneIndex"], "issues": _issues(row, view["findings"]),
                             "verdict": (row["mark"] or {}).get("verdict", ""), "note": (row["mark"] or {}).get("note", "")})
            write("lines.csv", _csv(rows, columns), "utf-8-sig")
            content = ["# " + p.get("title", project), ""]
            for scene in view["scenes"]:
                content.extend([f"## {scene['index']} · {scene['name']}", "",
                                "| n | id | speaker | 日语 | 中文 | start | duration | state | issues | verdict | note |",
                                "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"])
                for row in rows:
                    if row["scene"] == scene["index"]:
                        content.append("| " + " | ".join(_md(row[k]) for k in
                                       ("n", "id", "speaker", "text", "translation", "start", "duration", "state", "issues", "verdict", "note")) + " |")
                content.append("")
            write("lines.md", "\n".join(content))
        if "review" in kinds:
            content = ["# 审片记录 · " + p.get("title", project), "", "## Findings", ""]
            for finding in view["findings"]:
                content.append(f"- [{finding['severity']}] {finding['code']} · scene={finding.get('scene')} · line={finding.get('line')} · {finding['message']} ({finding['by']})")
            content.extend(["", "## 逐句配音与标记", ""])
            for row in view["lines"]:
                _, _, line = _locate(p, row["id"])
                take = line.get("fishTake") or {}
                audit = take.get("audit") or {}
                content.extend([f"### {row['n']} · {row['speakerName']} · {row['id']}", "",
                                row["text"], "", row["translation"], "",
                                "- state: " + row["state"], "- 自检: " + str(audit.get("passed")) + " · " + _issues(row, view["findings"]),
                                "- 标记: " + json.dumps(row["mark"], ensure_ascii=False),
                                "- ASR: " + str(audit.get("transcript") or ""),
                                "- Fish request: " + str(take.get("request") or ""), ""])
            write("review.md", "\n".join(content))
        if "srt" in kinds:
            write(project + ".zh.srt", core.subtitle(p, "zh"), "utf-8-sig")
            write(project + ".ja.srt", core.subtitle(p, "original"), "utf-8-sig")
        if "script" in kinds:
            text, expected = _script(p)
            write("bilingual.md", text)
            extra["scriptRoundTrip"] = _script_round_trip(folder / "bilingual.md", expected)
        if "chapters" in kinds:
            content = []
            for span in core.scene_times(p):
                seconds = int(span["start"])
                content.append(f"{seconds // 60:02}:{seconds % 60:02} {p['scenes'][span['scene']].get('name', '')}")
            write("chapters.txt", "\n".join(content) + "\n")
        if "audio" in kinds:
            audio_rows = []
            for row in view["lines"]:
                if not row["audio"]:
                    continue
                _, _, line = _locate(p, row["id"])
                recording = line.get("audio") or row["audio"]
                source = core.asset_path(recording)
                if not source.is_file():
                    raise FileNotFoundError("录音文件不存在：" + source.name)
                name = f"audio/{row['n']:03}-{core.safe_id(row['speaker'])}-{core.safe_id(row['id'])}.wav"
                target = core.contained(folder, name)
                target.parent.mkdir(parents=True, exist_ok=True)
                if source.suffix.lower() == ".wav":
                    shutil.copy2(source, target)
                else:
                    core.run(["ffmpeg", "-y", "-v", "error", "-i", str(source), "-ar", "48000", "-ac", "1", str(target)], capture_output=True)
                written.append(target)
                audio_rows.append({"n": row["n"], "speaker": row["speaker"], "line": row["id"], "file": name, "audio": recording})
            write("audio.csv", _csv(audio_rows, ("n", "speaker", "line", "file", "audio")), "utf-8-sig")
        files = [{"name": str(path.relative_to(folder)).replace("\\", "/"),
                  "url": "/api/review/file?" + urlencode({"project": project, "name": str(path.relative_to(folder)).replace("\\", "/")}),
                  "bytes": path.stat().st_size} for path in written]
        if "zip" in kinds:
            path = folder.with_suffix(".zip")
            temporary = core.WORK / "tmp" / ("review-export-" + uuid.uuid4().hex + ".zip")
            try:
                with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
                    for source in sorted(folder.rglob("*")):
                        if source.is_file() and source.resolve().is_relative_to(folder.resolve()):
                            archive.write(source, source.relative_to(folder).as_posix())
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
            files.append({"name": path.name, "url": core.media_url("outputs", path.relative_to(core.OUTPUTS)), "bytes": path.stat().st_size})
        _record(project, "export", by, after={"kinds": kinds, "files": [f["name"] for f in files]})
        return {"folder": str(folder), "files": files, **extra}


# These fields describe decisions/audits rather than rendered frames or samples.
_NON_RENDERED = {
    "updatedAt", "createdAt", "revisionOf", "title", "name", "stagingNotes", "directionReason",
    "fishTake", "audioText", "audioVoiceStyle", "captionAlignment", "speechReferences",
    "speechPreflight", "planningWarnings", "directorReport", "audit", "mark", "note", "by",
    "memoryDelivery", "audioFingerprint", "audioSourceRevision",
}


def scene_fingerprint(scene):
    def content(value):
        if isinstance(value, dict):
            return {key: content(item) for key, item in value.items() if key not in _NON_RENDERED}
        if isinstance(value, list):
            return [content(item) for item in value]
        return value

    raw = json.dumps([content(scene), core.scene_image_stamps(scene)], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def _clip_scene(project, index):
    scene = copy.deepcopy(project["scenes"][index])
    if project.get("continuousMusic") and not scene.get("bgm"):
        active = ""
        for previous in project["scenes"][:index]:
            active = previous.get("bgm") or active
            for cue in previous.get("musicCues", []):
                active = cue.get("url") or active
        if active:
            scene["bgm"] = active
    return scene


def _clip_fingerprint(project, index):
    scene = _clip_scene(project, index)
    scene["_projectRenderSettings"] = {key: value for key, value in project.items()
                                       if key not in {"id", "scenes", "sourceDescription", "sourceFileName", "credits", *_NON_RENDERED}}
    return scene_fingerprint(scene)


def _clip_status(p):
    saved = core.read_json(_folder(p["id"]) / "clips.json", {})
    rows = []
    for index, scene in enumerate(p["scenes"]):
        fingerprint = _clip_fingerprint(p, index)
        clip = copy.deepcopy(saved.get(scene["id"]))
        exists = False
        if clip:
            try:
                target = core.contained(core.OUTPUTS / "scenes" / p["id"], core.ROOT / clip["file"])
                exists = target.is_file()
            except (KeyError, ValueError):
                pass
            clip["stale"] = not exists or clip.get("fingerprint") != fingerprint
        rows.append({"index": index, "id": scene["id"], "name": scene.get("name", ""),
                     "fingerprint": fingerprint, "stale": clip is None or clip["stale"], "clip": clip})
    return {"project": p["id"], "scenes": rows, "missing": sum(r["clip"] is None for r in rows),
            "stale": sum(r["stale"] for r in rows)}


def clip_status(project):
    with LOCK:
        return _clip_status(_load(project))


def render_scenes(project, indexes=None, by="codex", progress=None, *, allow_stage_issues=None):
    import stage_gate
    _by(by)
    from make_short_test import render

    report = []
    with RENDER_LOCK:
        with LOCK:
            p = _load(project)
            status = _clip_status(p)
            if indexes is None:
                indexes = [r["index"] for r in status["scenes"] if r["stale"]]
            if not isinstance(indexes, (list, tuple)) or any(type(i) is not int or not 0 <= i < len(p["scenes"]) for i in indexes):
                raise ValueError("场景序号无效（从 0 开始）")
            indexes = list(dict.fromkeys(indexes))
        for done, index in enumerate(indexes):
            with LOCK:
                current = _load(project)
                report_path = _folder(project) / "render-stage-gate.json"
                gate = stage_gate.enforce(current, report_path, allow_stage_issues)
                scene = _clip_scene(current, index)
                scene_id = core.safe_id(scene["id"])
                fingerprint = _clip_fingerprint(current, index)
                clip_project = copy.deepcopy(current)
                job = f"{project}--clip-{scene_id}"
                if len(job) > 80:
                    job = project[:35] + "--clip-" + scene_id[:23] + "-" + fingerprint
                clip_project.update(scenes=[scene])
                folder = core.OUTPUTS / "scenes" / project
                folder.mkdir(parents=True, exist_ok=True)
                output = folder / f"{index:02}-{scene_id}-{fingerprint}.mp4"
            if progress:
                progress(f"渲染场景 {index} · {scene.get('name', scene_id)}", done / max(1, len(indexes)))
            temporary = folder / (output.stem + "-rendering-" + uuid.uuid4().hex[:8] + ".mp4")
            try:
                render(clip_project, analyze=False, output=temporary, job=job, allow_stage_issues=allow_stage_issues)
                os.replace(temporary, output)
            finally:
                temporary.unlink(missing_ok=True)
            with LOCK:
                path = _folder(project) / "clips.json"
                clips = core.read_json(path, {})
                before = clips.get(scene_id)
                value = {"stageGate": gate, "file": output.relative_to(core.ROOT).as_posix(),
                         "url": core.media_url("outputs", output.relative_to(core.OUTPUTS)),
                         "fingerprint": fingerprint, "seconds": core.timeline(clip_project)[1], "renderedAt": _now()}
                clips[scene_id] = value
                core.atomic_json(path, clips)
                for old in folder.glob(f"*-{scene_id}-*.mp4"):
                    safe = core.contained(folder, old.resolve())
                    if safe != output.resolve() and re.fullmatch(r"\d+-" + re.escape(scene_id) + r"-[0-9a-f]{12}\.mp4", safe.name):
                        safe.unlink()
                _record(project, "render", by, scene=index, before=before, after=value)
                report.append({"index": index, **value,
                               "stale": _clip_fingerprint(_load(project), index) != fingerprint})
    return {"project": project, "clips": report}


def _takes_context(project):
    p = _load(project)
    source = p.get("revisionOf") or project
    source_project = _load(source)
    path = core.WORK / "fish-v10" / (core.safe_id(source) + "-break-final.json")
    selected = core.read_json(path)
    if selected is None:
        # Fresh auto films have no legacy break table. Their alternatives must
        # remain adoptable in the same review flow as older assembled films.
        path = path.with_name(core.safe_id(source) + "-auto-final.json")
        selected = core.read_json(path)
    return p, source_project, path, {} if selected is None else selected


def redo(project, lines, takes=2, by="codex"):
    with SPEECH_LOCK:
        return _redo(project, lines, takes, by)


def _redo(project, lines, takes=2, by="codex"):
    _by(by)
    if not isinstance(lines, (list, tuple)) or not lines:
        raise ValueError("需要至少一个台词 ID")
    if type(takes) is not int or not 1 <= takes <= 10:
        raise ValueError("takes 必须为 1–10")
    # Imports are deliberately confined to speech operations.
    from fish_v10 import take, audit_take
    from emotion_fish import auto_takes

    result = []
    for lid in dict.fromkeys(lines):
        with LOCK:
            p, source, _, selected = _takes_context(project)
            si, _, film_line = _locate(p, lid)
            if is_silent_reaction(film_line):
                raise ValueError("静音反应句不能重录：" + lid)
            _, _, line = _locate(source, lid)
            line = copy.deepcopy(line)
            # Film direction can be edited independently of the source project.
            for key in ("text", "translation", "voiceStyle", "emotion", "voiceCharacter", "fishText", "fishFamily", "fishTextBy", "fishTextWhy"):
                if key in film_line:
                    line[key] = film_line[key]
            line["audio"] = film_line.get("audio")  # fish_audio.line_voice 用它判断旧片是否沿用旧声线
            if film_line.get("lockedAudio") or not line.get("text"):
                raise ValueError("锁定录音或无台词的句子不能自动重录：" + lid)
            path = _folder(project) / "candidates.json"
            candidates = core.read_json(path, {})
            previous = selected.get(lid, {})
            used = [previous, *previous.get("attempts", []), *candidates.get(lid, [])]
            start = max((int(t["take"]) for t in used if t.get("take") is not None), default=-1) + 1
            variant = "auto" if line.get("fishText") else previous.get("variant", "break")
            speed = previous.get("speed", .9)
        generated = (auto_takes(line, speed, takes, start, scene=p["scenes"][si], project=p) if variant == "auto" else
                     (take(line, variant, speed, n) for n in range(start, start + takes)))
        for candidate in generated:
            n = candidate["take"]
            if variant != "auto":
                candidate["audit"] = audit_take(candidate)
            candidate.update(at=_now(), chosen=False, voiceStyle=line.get("voiceStyle", "auto"))
            with LOCK, _candidate_guard(project):
                candidates = core.read_json(path, {})
                if any(c["file"] == candidate["file"] for c in candidates.get(lid, [])):
                    raise ValueError("候选录次被其他任务占用，请重试")
                candidates.setdefault(lid, []).append(candidate)
                core.atomic_json(path, candidates)
                _record(project, "redo", by, lid, si, None, {"file": candidate["file"], "take": n, "audit": candidate["audit"]})
            result.append({"line": lid, **candidate})
    return {"project": project, "candidates": result}


def choose(project, line, file, by="codex"):
    _by(by)

    with LOCK, _candidate_guard(project):
        candidates_path = _folder(project) / "candidates.json"
        candidates = core.read_json(candidates_path, {})
        candidate = next((c for c in candidates.get(line, []) if c["file"] == file), None)
        if candidate is None:
            raise ValueError("找不到该句的候选录音")
        local_irodori = candidate.get("source") == "luka_irodori"
        selected_path = None if local_irodori else _takes_context(project)[2]
        prepared = {}

        def edit(p, source):
            si, _, item = _locate(p, line)
            if is_silent_reaction(item):
                raise ValueError("静音反应句不能采用录音：" + line)
            if not _exists(candidate.get("audio")):
                raise FileNotFoundError("候选录音文件不存在")
            old = item.get("audio")
            if local_irodori:
                from importlib import import_module
                from importlib.util import find_spec

                if find_spec('luka_irodori') is None:
                    raise ValueError('此历史候选需要原制作库中的 Irodori 候选模块')
                import_module('luka_irodori').bind_candidate(item, candidate)
            else:
                from assemble_fish_v10 import revoice_line

                if candidate.get("text", item["text"]) != item["text"] or candidate.get("voiceStyle", item.get("voiceStyle", "auto")) != item.get("voiceStyle", "auto"):
                    raise ValueError("候选录音对应旧文本或旧语气，请先重录")
                if candidate.get("fishText") != item.get("fishText"):
                    raise ValueError("候选录音对应旧情感标签，请先重录")
                take = {**candidate, "text": item["text"], "speaker": item["speaker"], "translation": item.get("translation", "")}
                revoice_line(p, line, take)
                for key in ("tagRung", "family", "fit", "tagsBy", "baseFishText", "tagsVersion", "emotionDropped"):
                    if key in candidate:
                        item.setdefault("fishTake", {})[key] = copy.deepcopy(candidate[key])
                selected = core.read_json(selected_path, {})
                previous = selected.get(line, {})
                take["attempts"] = previous.get("attempts", []) + [{k: v for k, v in candidate.items() if k != "attempts"}]
                selected[line] = take
                prepared["selected"] = selected
            item.pop("audioText", None)
            item.pop("audioVoiceStyle", None)
            item.pop("audioFishText", None)
            return [{"line": line, "scene": si, "field": "audio", "before": old, "after": candidate["audio"]}], {}

        watched = (selected_path, candidates_path) if selected_path else (candidates_path,)
        result = _mutate(project, edit, by=by, action="choose", note="采用候选 " + file,
                         line=line, watched=watched)
        if selected_path:
            core.atomic_json(selected_path, prepared["selected"])
        for c in candidates.get(line, []):
            c["chosen"] = c["file"] == file
        core.atomic_json(candidates_path, candidates)
        return {"row": line_detail(project, line)["row"], "revision": result["revision"]}
