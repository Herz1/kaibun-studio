"""Manifest -> logical lines -> physical lines -> gated studio project."""
from copy import deepcopy
import hashlib
import os
import re
import tempfile
from pathlib import Path
import json
import time

import core
import breathing_rhythm as br
import stage_state_validator as stage
import shot_planner
import director_tools
import music
import mixing

from . import audio, manifest

SLOTS = [(), (.50,), (.32, .68), (.226, .50, .774), (.138, .38, .62, .862)]
POSITIONS = [(), ("center",), ("left", "right"), ("left", "center", "right"),
             ("far_left", "left", "right", "far_right")]
DEFAULTS = dict(fps=30, width=1920, height=1080, continuousMusic=True, typewriter=False,
                dimInactiveActors=True, shotPolicy="calm", stage=dict(silhouetteStill=True),
                dialogueStyle=dict(theme="gal_pill", box="enza", noMidSplit=True, showSpeakerBadge=True,
                                   fontSize=40, boxLeft=160, boxWidth=1600, bottomMargin=28,
                                   minBoxHeight=132, maxChars=36, opacity=.9),
                performancePlugin=dict(enabled=True, microActing=True, strictLipSync=True),
                mixSettings=dict(ducking=True, musicPresenceDb=-4.))
EMOTIONS = {
    "surprised": "慌|僵住|吓|急忙|焦急|一愣|愣住|惊|心里一紧|微怔|睁大|瞪",
    "shy": "脸红|微红|耳红|别眼|移线|嘴硬|微窘|害羞|别扭|鼓嘴|轻咳|捏兔耳",
    "angry": "发抖|怒|赌气|气呼呼|不满|生硬|抗议",
    "sad": "眼红|委屈|低头|叹气|担心|担忧|别开脸|攥紧|自嘲|苦涩|咬唇|犹豫|低声|憋|愧疚|凝固|握拳|轻踢",
    "thinking": "皱眉|苦恼|严肃|认真|直视|坚定|环顾|看表|压低|思考|盘算|记笔记|看监视器|分派|核对",
    "happy": "微笑|轻笑|失笑|忍笑|开心|欢呼|元气|亮|得意|拍手|温和|柔和|松气|温柔|点头|挥手|赞叹|鼓劲|满意"
}


def emotion(row, mode="cue"):
    if mode == "calm":
        return "calm"
    aliases = dict(excited="happy", gentle="happy", serious="thinking", tsun="angry")
    if mode == "voice":
        aliases.update(hesitant="thinking", sarcastic="thinking", frustrated="sad", tired="sad")
    else:
        for name, pattern in EMOTIONS.items():
            if re.search(pattern, row.get("cue") or ""):
                return name
        aliases.update(gold="happy", warm="happy", frustrated="angry")
    tag = row.get("voice", "").split("_")[-1]
    return aliases.get(tag, tag if tag in EMOTIONS else "calm")


def layout(roles, outfits, direction, legacy):
    roles = list(roles)
    if not legacy:
        roles.sort(key=lambda r: r == "producer")
    n = len(roles)
    if n > 4 or len(set(roles)) != n:
        raise ValueError(f"同框阵容无效 {roles}")
    style = direction.get("layout") if legacy else "fixed"
    result = []
    for i, role in enumerate(roles):
        item = dict(character=role, framing="waist" if n <= 2 else "knees")
        if style == "position":
            item["position"] = POSITIONS[n][i]
        else:
            item["x"] = SLOTS[n][i]
            if style != "compact":
                item.update(y=0, scale=1)
        if role in direction.get("silhouettes", ["producer"]):
            item.update(type="silhouette", silhouette=True)
        elif role in outfits:
            item["outfit"] = outfits[role]
        result.append(item)
    return result


def dialogue(row, direction, override):
    role, lid = row["speaker"], row["id"]
    line = dict(id=lid, speaker=role, text=row["text"], translation=row["translation"],
                emotion=emotion(row, direction.get("emotion", "cue")), eyeDirection="auto",
                preGap=direction.get("preGap", .24), postGap=direction.get("postGap", .48))
    if direction.get("emotion") != "calm":
        line["actingNotes"] = row.get("cue") or ""
    if row.get("silent") or row["text"].strip() == "……":
        line.update(silentLine=True, audio="", audioDuration=0., preGap=.25, postGap=.25,
                    duration=row.get("silentDuration") or 1.8)
    for key in ("actingCues", "captionCues", "offscreen"):
        if key in row:
            line[key] = row[key]
    line.update(override)
    if line.get("speakerName"):
        line["speaker"] = "narrator"
    return line


def scenes_from_rows(m, rows, legacy):
    direction = m["direction"]
    ids = list(rows)
    seen = []
    scenes = []
    for spec in m["scenes"]:
        config = deepcopy(spec)
        start, end = config.pop("range")
        if isinstance(start, int):
            selected = [k for k, r in rows.items() if start <= r["num"] <= end]
        else:
            selected = ids[ids.index(start):ids.index(end)+1]
        if not selected:
            raise ValueError(f"{spec['id']} 空场 {start}..{end}")
        seen.extend(selected)
        frames = iter(config.pop("frames", []))
        frame = next(frames, None)
        overrides = {x["id"]: x for x in config.pop("overrides", [])}
        if overrides.keys()-set(selected):
            raise ValueError(f"跨场覆盖 {overrides.keys()-set(selected)}")
        outfits = config.pop("outfits", {})
        config.pop("firstPreGap", None)
        config.pop("lastPostGap", None)
        config["background"] = m["backgrounds"].get(config["background"], config["background"])
        lines = []
        for lid in selected:
            row = rows[lid]
            line = dialogue(row, direction, overrides.get(lid, {}))
            default = list(dict.fromkeys([line["speaker"], "producer"])) if not line.get("offscreen") else []
            roles = frame["roles"] if frame else default
            # A line override must reach the renderer's activeCast without changing later lines.
            local_outfits = line.get("outfits") if not legacy else None
            line["activeCast"] = layout(roles, {**outfits, **local_outfits} if local_outfits else outfits,
                                        direction, legacy)
            # Per-line stills use the same stage slots and validation as Spine.
            sprites = line.pop("spriteByRole", {})
            if sprites:
                if set(sprites) - set(roles):
                    raise ValueError(f"{lid} 立绘角色不在镜头中")
                for member in line["activeCast"]:
                    sprite = sprites.get(member["character"])
                    if sprite is not None:
                        if not isinstance(sprite, dict) or not sprite.get("spriteUrl"):
                            raise ValueError(f"{lid} 缺少静态立绘")
                        for key in ("spriteUrl", "scale", "x", "y", "flip"):
                            if key in sprite:
                                member[key] = sprite[key]
                        member["staticSprite"] = True
            if frame and frame["through"] in (lid, row.get("num")):
                frame = next(frames, None)
            lines.append(line)
        if frame:
            raise ValueError(f"{spec['id']} 未找到站位终点 {frame}")
        order = config.pop("castOrder", None)
        config.update(lines=lines, cast=layout(order, outfits, direction, True)
                      if legacy and order else lines[0]["activeCast"])
        scenes.append(config)
    notice = m.get("notice", {}).get("line", {}).get("source")
    if seen != [i for i in ids if i != notice]:
        raise ValueError("分场范围须无遗漏、无重复，保持台本顺序")
    return scenes


def cards(m, rows):
    result = {}
    for key in ("cover", "notice", "closing"):
        if key not in m:
            continue
        scene = deepcopy(m[key])
        line = scene.pop("line")
        src = line.pop("source", None)
        if src:
            r = rows[src]
            if m["direction"].get("cgAfterPacing"):
                line = dialogue(r, m["direction"], line)
            else:
                line.update(text=r["text"], translation=r["translation"], speaker=r["speaker"])
        scene["lines"] = [line]
        result[key] = scene
    return result


def pacing(project, m, facts):
    br.apply_relaxed_breathing(project, facts)
    br.apply_relaxed_scene_pacing(project, **m["pacing"])
    for scene, spec in zip(project["scenes"], m.get("scenes", [])):
        first, last = scene["lines"][0], scene["lines"][-1]
        first["preGap"] = max(first["preGap"], spec.get("firstPreGap", 0))
        if "lastPostGap" in spec:
            last["postGap"] = max(last["postGap"], spec["lastPostGap"])
            if not last.get("silentLine"):
                last["duration"] = round(last["audioDuration"]+last["postGap"], 3)


def reserve_clock_holds(project):
    """Allocate opt-in clock/worldline transitions before speech, retaining existing breathing gaps."""
    HOLD_TYPES = ("timestop_in", "timestop_out", "reading_steiner", "time_leap", "nixie_meter",
                  "heist_date", "heist_choice", "mirai_log")
    for scene in project["scenes"]:
        for idx, line in enumerate(scene["lines"]):
            fx = line.get("fx") or []
            holds = [f for f in (fx if isinstance(fx, list) else [fx])
                     if isinstance(f, dict) and f.get("holdPerformance") is True
                     and f.get("type") in HOLD_TYPES]
            if not holds:
                continue
            if len(holds) != 1:
                raise ValueError(f"{line['id']} requires a single clock/worldline hold transition")
            cue = holds[0]
            seconds = float(cue["dur"])
            if not 0 < seconds <= 6.5:
                raise ValueError(f"{line['id']} invalid hold duration: {seconds}")
            gap = round(float(line.get("preGap", 0)) + seconds, 6)
            # The player and core both cap preGap at five seconds.
            if gap > 5:
                if not idx:
                    raise ValueError(f"{line['id']} hold transition exceeds the initial 5s gap")
                prev = scene["lines"][idx-1]
                prev["postGap"] = round(prev.get("postGap", 0) + gap - 5, 6)
                prev["duration"] = round(prev["duration"] + gap - 5, 6)
            line["preGap"] = min(5, gap)
            cue["at"] = -seconds


def bind_cg(project, m, late=False):
    d = m["direction"]
    lines = [l for s in project["scenes"] for l in s["lines"]]
    ids = [l["id"] for l in lines]
    used = set()
    for spec in m.get("cg", []):
        run = lines[ids.index(spec["start"]):ids.index(spec["end"])+1]
        if not run or any(l["id"] in used for l in run):
            raise ValueError(f"CG 重叠或范围错误 {spec}")
        used.update(l["id"] for l in run)
        durations = [l["duration"]+(0 if late else l["preGap"]) for l in run]
        total, cursor = sum(durations), 0.
        if not late and not spec.get("keepTiming"):
            run[0]["preGap"] = max(run[0]["preGap"], d.get("cgPre", 1.2))
            last = run[-1]
            if not last.get("silentLine") and d.get("cgPost", .55):
                last["postGap"] = max(last["postGap"], d.get("cgPost", .55))
                last["duration"] = round(last["audioDuration"]+last["postGap"], 3)
            if d.get("cgAfterPacing"):
                continue
        for line, duration in zip(run, durations):
            zoom = d.get("zoom", .055)
            digits = 6 if late else 5
            line["cg"] = dict(code=spec["code"], url=m["cgUrls"][spec["code"]], hideCast=True,
                              z0=round(1+zoom*cursor/total, digits),
                              z1=round(1+zoom*(cursor+duration)/total, digits))
            cursor += duration
        run[0]["cg"]["fadeIn"] = d.get("fadeIn", .5 if late else .55)
        run[-1]["cg"]["fadeOut"] = d.get("fadeOut", .45)


def shots(project, direction, legacy):
    shot_planner.plan_shots(project)
    if direction.get("plannerOnly"):
        return
    for s in project["scenes"]:
        for l in s["lines"]:
            roles = [a["character"] for a in l.get("activeCast", [])]
            if l.get("cg") or not roles:
                if legacy and direction.get("layout") == "position" and not s["id"].startswith("op-"):
                    continue
                l["shot"] = dict(type="stage", note=direction.get("stillNote", "全屏卡片"))
                continue
            n = len(roles)
            note = "精准对齐同框角色" if direction.get("layout") == "position" else l.get("actingNotes", "")
            l["shot"] = dict(type={1:"single", 2:"two"}.get(n,"group"), subjects=roles,
                             framing="waist" if n <= 2 else "knees", auto=True, note=note)
            if project.get("shotPolicy") != "calm" and l["duration"]+l["preGap"] >= 7.5:
                l["shot"]["move"] = dict(kind="push", amount=.035)


def sounds(project, legacy):
    catalog = director_tools._sound_catalog()

    def resolve(key):
        item = catalog.get(key) or {}
        if not item.get("url") or not core.asset_path(item["url"]).is_file():
            raise ValueError("音效目录缺少本机文件 " + str(key))
        return item["url"]

    for span, scene in zip(core.scene_times(project), project["scenes"]):
        if scene.get("bgmId"):
            url = resolve(scene["bgmId"])
            if scene.get("bgm") != "":
                scene["bgm"] = url
        loop = scene.pop("loop", None)
        if loop:
            key = loop["soundId"]
            period = float(catalog[key]["seconds"])
            if period <= 0:
                raise ValueError(key)
            at, seconds = 0., span["end"]-span["start"]
            while at < seconds-.08:
                scene.setdefault("soundCues", []).append(dict(loop, offset=at, anchor="scene",
                    lineId=scene["lines"][0]["id"], maxSeconds=min(period, seconds-at)))
                at += period
        by_id = {l["id"]: l for l in scene["lines"]}
        for kind in ("musicCues", "soundCues"):
            for cue in scene.get(kind, []):
                lid = cue.get("lineId")
                if lid and lid not in by_id:
                    raise ValueError(f"{scene['id']} {kind} 失效锚点 {lid}")
                key = cue.pop("catalogId", None) or cue.get("soundId")
                original = cue.pop("legacyUrl", None)
                if original and legacy:
                    cue["url"] = original
                elif key:
                    cue["url"] = resolve(key)
                    if not legacy:
                        cue["soundId"] = key
                elif not cue.get("musicMuted") and scene["id"] != "op-cover":
                    raise ValueError(f"要求 soundId {cue}")
                if cue.get("musicMuted"):
                    cue["url"] = ""
                elif not core.asset_path(cue["url"]).is_file():
                    raise FileNotFoundError(cue["url"])
                if not legacy and kind == "soundCues" and ("时钟" in cue.get("reason","") or key == "ks-carillon"):
                    cue.update(anchor="scene", maxSeconds=cue.get("maxSeconds", 2.6))
                if kind == "musicCues" and cue.get("anchor") == "speech-end" and lid:
                    cue["offset"] = cue.get("offset", 0)+by_id[lid]["audioDuration"]
    music.music_events(project)
    entries, _ = core.timeline(project)
    for t, s in zip(core.scene_times(project), project["scenes"]):
        mixing.effect_events(s, entries, t["start"], t["end"])


def bind_items(project, m, splits=()):
    """Resolve logical anchors once, after pacing, split expansion and shots."""
    if isinstance(splits, dict):
        splits = splits.get("splits", [])
    if not splits and not m.get("items"):
        return
    children = {row["id"]: row["ids"] for row in splits}
    entries = {e["data"]["id"]: e for e in core.timeline(project)[0]}
    specs = list(m.get("items", []))
    # A v2 inline override may already have been copied by split.expand.
    # Collapse those copies only. Old unversioned overrides keep their timing.
    for parent, ids in children.items():
        popup = entries[ids[0]]["data"].get("itemPopup")
        if popup and (popup.get("mode") or project.get("stage", {}).get("itemLayoutVersion") == 2):
            if any(s["fromLine"] == parent and s.get("url") == popup.get("url") for s in specs):
                continue
            specs.append({**popup, "id": popup.get("id", parent), "fromLine": parent, "toLine": parent})
            for lid in ids:
                entries[lid]["data"].pop("itemPopup", None)
    for spec in specs:
        first = children.get(spec["fromLine"], [spec["fromLine"]])[0]
        last = children.get(spec["toLine"], [spec["toLine"]])[-1]
        a, b = entries.get(first), entries.get(last)
        if not a or not b or a["scene"] != b["scene"] or a["line"] > b["line"]:
            raise ValueError(f"ITEM_SPAN {first}..{last}")
        scene = project["scenes"][a["scene"]]
        event = deepcopy(spec)
        offset = event.pop("start", 0)
        event.pop("fromLine")
        event.pop("toLine")
        event.update(groupId=event.pop("id"), firstId=first, lastId=last, offset=offset)
        event.setdefault("duration", round(b["end"]-a["start"]-offset, 9))
        if event.get("mode") == "focus":
            event.setdefault("hideCast", True)
            event.setdefault("bgBlurPx", 14)
            event.setdefault("dimColor", "rgba(12,14,22,0.42)")
            event.setdefault("insertReason", event["groupId"])
        if event.get("mode") == "cinematic_cg":
            cg = a["data"].get("cg", scene.get("cg"))
            if isinstance(cg, dict):
                event.setdefault("url", cg.get("url"))
        try:
            path = core.asset_path(event.get("url") or "")
            event["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        except (OSError, ValueError) as exc:
            raise ValueError(f"ITEM_SOURCE {first}: {exc}") from exc
        # A revision can inherit the old popup on each physical line.
        # Replace only the same asset explicitly rebound by this manifest.
        for line in scene["lines"][a["line"]:b["line"]+1]:
            if line.get("itemPopup") and line["itemPopup"].get("url") == event["url"]:
                line.pop("itemPopup")
        events = scene.setdefault("itemEvents", [])
        if m.get("script", {}).get("format") == "revision":
            events[:] = [old for old in events if old.get("groupId") != event["groupId"]]
        events.append(event)


def gates(project, facts, seams):
    ids = [l["id"] for s in project["scenes"] for l in s["lines"]]
    if len(set(ids)) != len(ids):
        raise ValueError("重复 lineId")
    core.validate_project(project)
    stage.require_clean(stage.project_issues(project))
    audit = br.audit_breathing_report(project, facts)
    # Only the exact new intra-sentence edges have a different timing contract.
    failures = audit["sceneTransitionIssues"] + audit["unmeasuredPairs"] + audit["switchIssues"]
    for issue in audit["sameSpeakerIssues"]:
        if (issue["prevId"], issue["lineId"]) not in seams:
            failures.append(issue)
    actual = {(a["id"], b["id"]): (a["postGap"], b["preGap"]) for s in project["scenes"]
              for a, b in zip(s["lines"], s["lines"][1:])}
    for pair, gap in seams.items():
        if actual.get(pair) != (gap, 0):
            failures.append(dict(pair=pair, expected=gap, actual=actual.get(pair)))
    return dict(core="ok", stage="ok", breathing=len(failures), issues=failures, seams=len(seams))


def revision(m, pid, dry, legacy):
    project = core.read_json(m["_dir"]/m["script"]["path"])
    project.update(id=pid, revisionOf=m["revisionOf"])
    project.pop("updatedAt", None)
    project["dialogueStyle"].update(m["settings"].get("dialogueStyle", {}))
    if "stage" in m["settings"]:
        project.setdefault("stage", {}).update(m["settings"]["stage"])
    project["scenes"] = [s for s in project["scenes"] if s["id"] != "ed" and not s.get("edSequence")]
    for s in project["scenes"]:
        for l in s["lines"]:
            if l["id"] in m["audio"]["files"]:
                path = audio.AUDIO / m["audio"]["files"][l["id"]]
                seconds = round(audio.sf.info(path).duration, 6)
                audio.playback(l, path, dry)
                l.update(audioDuration=seconds, audioModel=m["audio"]["model"],
                         wordTimes=core.read_json(audio.WORDS/(path.name+".json")),
                         duration=round(seconds+l["postGap"], 3))
    if not legacy:
        for scene in project["scenes"]:
            transition = scene.get("transition") or {}
            if transition.get("type") == "clock_wipe":
                transition.update(m["direction"].get("clock", {}))
        pacing(project, m, None)
    return project


def build(m, pid=None, dry=False, regression=False, *, storyboard=False):
    if storyboard and (not dry or regression or m["script"]["format"] == "revision" or m["audio"].get("segments")):
        raise ValueError("分镜预检仅用于未拆段的新台本，须指定 --dry-run")
    pid = core.safe_id(pid or m["id"])
    legacy = m["longLines"]["mode"] == "join"
    report = dict(id=pid, mode=m["longLines"]["mode"], manual=[], dropped=[], splits=[], qa=[])
    seams = {}
    if m["script"]["format"] == "revision":
        project = revision(m, pid, dry, legacy)
        facts = None
    else:
        rows = manifest.parse_script(m)
        rec = audio.Recordings(m, dry)
        facts = rec.facts
        settings = deepcopy(DEFAULTS)
        for k, val in m["settings"].items():
            if isinstance(val, dict) and k in settings:
                settings[k].update(val)
            else:
                settings[k] = val
        project = {**settings, "id":pid, "scenes":scenes_from_rows(m, rows, legacy)}
        extra = cards(m, rows)
        for scene in [*project["scenes"], *extra.values()]:
            for line in scene["lines"]:
                if not line.get("silentLine"):
                    lid = line["id"]
                    if storyboard:
                        # Time estimates are only used for the layout rehearsal.
                        seconds = max(2.6, len(line["text"]) / 4.62)
                        line.update(audioDuration=seconds, duration=seconds + line["postGap"])
                        facts[lid] = dict(wavDuration=seconds, start=0, end=seconds)
                    else:
                        rec.original(line, rows[lid]["speaker"], not legacy and lid in rec.parts)
        bind_cg(project, m)
        pacing(project, m, facts)
        if m["direction"].get("cgAfterPacing"):
            bind_cg(project, m, True)
        project["scenes"] = [extra[k] for k in ("cover", "notice") if k in extra] + project["scenes"]
        if "closing" in extra:
            project["scenes"].append(extra["closing"])
        if not legacy:
            from .split import expand
            seams = expand(project, rec, m["longLines"]["gaps"], report, m.get("zhAnchors"))
        guest_voices = m["audio"].get("fishVoices", {})
        if guest_voices:
            from fish_audio import FISH_MODEL
            for scene in project["scenes"]:
                for line in scene["lines"]:
                    voice = guest_voices.get(line["speaker"])
                    if voice and line.get("audio"):
                        line.update(audioProvider="fish", voiceProvider="fish",
                                    audioModel=FISH_MODEL, audioVoiceCharacter=voice)
        reserve_clock_holds(project)
        sounds(project, legacy)
        shots(project, m["direction"], legacy)
    if "edSequence" in m:
        project["scenes"].append(dict(id="ed", name="片尾", cast=[], lines=[],
                                      edSequence=deepcopy(m["edSequence"])))
    bind_items(project, m, report["splits"])
    if not regression:
        if m.get("revisionOf"):
            project["revisionOf"] = m["revisionOf"]
        project.pop("pipelineOwner", None)
        project["film_kit"] = dict(generator="film_kit", version=1, id=pid, mode=report["mode"], ed=m.get("ed"))
    report["gates"] = gates(project, facts, seams)
    if storyboard:
        report["gates"]["timing"] = "estimated"
    report["seconds"] = round(core.timeline(project)[1], 3)
    report["lines"] = sum(len(s["lines"]) for s in project["scenes"])
    return project, report


def guard(pid, replace=False):
    target = core.PROJECTS/(core.safe_id(pid)+".json")
    if target.exists():
        old = core.read_json(target) if replace else {}
        tag = old.get("film_kit") or {}
        if (not replace or not isinstance(tag, dict) or tag.get("generator") != "film_kit"
                or tag.get("id") != pid or old.get("id") != pid):
            raise FileExistsError(f"保护已有工程 {target}")
    return target


def write_project(project, report, replace=False):
    if report["gates"].get("timing") == "estimated":
        raise ValueError("分镜估时不可写入正式工程")
    if report["gates"]["breathing"]:
        raise ValueError(report["gates"]["issues"][:3])
    target = guard(project["id"], replace)
    if target.exists():
        guard(project["id"], replace)
        core.save_project(project)
    else:
        project["updatedAt"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".tmp", delete=False) as f:
            tmp = Path(f.name)
        try:
            tmp.write_text(json.dumps(project, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf8")
            os.link(tmp, target)  # Atomic create, including when two workers race.
        finally:
            tmp.unlink(missing_ok=True)
    return target
