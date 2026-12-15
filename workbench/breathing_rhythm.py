"""Offline voice-gap measurement and opt-in, in-memory studio project adjustments.

Times are seconds. Optional facts map line IDs to voice_bounds results. A silent
line interrupts a pair. Scene padding applies to the actual first and last lines.
"""
from __future__ import annotations

from math import ceil
from pathlib import Path
from statistics import median
from urllib.parse import urlsplit

import numpy as np
import soundfile as sf


STUDIO = Path(__file__).resolve().parent


def _audio_path(audio_ref):
    ref = str(audio_ref).replace("\\", "/")
    url = urlsplit(ref)
    if url.path.lstrip("/").startswith("media/"):
        # Use the same mount table, URL decoding and containment checks as the player.
        from core import asset_path
        return asset_path(ref)
    if url.scheme in ("http", "https"):
        raise ValueError("Only local files and studio media URLs are supported")
    path = Path(ref)
    if path.is_absolute():
        return path
    if path.parts and path.parts[0] == "studio":
        path = Path(*path.parts[1:])
    for base in (STUDIO, STUDIO / "work", STUDIO / "work/audio", Path.cwd()):
        if (base / path).is_file():
            return base / path
    raise FileNotFoundError(audio_ref)


def voice_bounds(audio_ref, rel_db=32.0) -> dict:
    """Measure first/last active 10 ms frames. Silence earns no inferred gap."""
    samples, rate = sf.read(_audio_path(audio_ref), dtype="float32", always_2d=True)
    duration = len(samples) / rate
    bounds = {"wavDuration": duration, "start": 0.0, "end": duration}
    if not len(samples):
        return bounds
    # Average energy across channels so opposite phases cannot cancel.
    power = np.mean(samples ** 2, axis=1)
    hop = max(1, round(rate * .01))
    frames = np.arange(0, len(power), hop)
    rms = np.sqrt(np.add.reduceat(power, frames) / np.minimum(hop, len(power) - frames))
    if rms.max() <= 1e-9:
        return bounds
    db = 20 * np.log10(np.maximum(rms, 1e-9))
    active = np.flatnonzero(db >= db.max() - rel_db)
    if active.size:
        bounds["start"] = int(frames[active[0]]) / rate
        bounds["end"] = min(duration, (int(frames[active[-1]]) + hop) / rate)
    return bounds


def _scenes(project):
    for scene in project.get("scenes") or []:
        name = str(scene.get("id") or "")
        if not name.startswith("op-") and name != "ed" and scene.get("lines"):
            yield scene


def _measure(project, facts):
    # Object keys keep auto-measurement independent of missing or repeated line IDs.
    measured = {}
    for scene in project.get("scenes") or []:
        for line in scene.get("lines") or []:
            if line.get("silentLine"):
                continue
            if facts is not None:
                if facts.get(line.get("id")):
                    measured[id(line)] = facts[line["id"]]
            elif line.get("audio"):
                measured[id(line)] = voice_bounds(line["audio"])
    return measured


def _gap(line, key):
    return float(line.get(key) or 0)


def _pad_post(line, minimum, wav_duration=None):
    old = _gap(line, "postGap")
    post = max(old, minimum)
    audio = line.get("audioDuration")
    if audio is None:
        audio = wav_duration if wav_duration is not None else max(0, _gap(line, "duration") - old)
    duration = round(float(audio) + post, 3)
    if old == post and line.get("duration") == duration:
        return False
    line["postGap"] = post
    line["duration"] = duration
    return True


def _net(prev, cur, measured):
    left, right = measured[id(prev)], measured[id(cur)]
    tail = max(0, float(left["wavDuration"]) - float(left["end"]))
    return tail + _gap(prev, "postGap") + _gap(cur, "preGap") + float(right["start"])


def _stops_music(cue):
    return (cue.get("musicMuted") or cue.get("url") == ""
            or cue.get("action") in ("stop", "mute") or cue.get("type") == "stop")


def _emotional(prev, cur, stops, slow_speakers):
    before = str(prev.get("text") or "").rstrip(' \t\n」』”’）)。！!')
    after = str(cur.get("text") or "").lstrip(' \t\n「『“‘（(')
    return (before.endswith(("…", "？", "?")) or after.startswith("…")
            or prev.get("speaker") in slow_speakers or cur.get("musicMuted")
            or cur.get("id") in stops or any(_stops_music(c) for c in cur.get("musicCues") or []))


def _summary(same, switch):
    return {"sameSpeakerPairs": len(same), "switchPairs": len(switch),
            "minSameNet": min(same, default=0.0), "minSwitchNet": min(switch, default=0.0)}


def apply_relaxed_breathing(project, facts=None, *, same_min_pre=0.48, same_emo_min_pre=0.58,
                            same_target_net=1.55, same_emo_target_net=1.85, switch_min_pre=0.18,
                            switch_target_net=0.95, switch_emo_target_net=1.12,
                            slow_speakers=("mano", "rinze", "hiori")) -> dict:
    """Raise preGap first, then add only the remaining shortfall to the previous line."""
    measured = _measure(project, facts)
    adjusted = 0
    same, switch = [], []
    for scene in _scenes(project):
        stops = {cue["lineId"] for cue in scene.get("musicCues") or []
                 if cue.get("lineId") and _stops_music(cue)}
        prev = None
        for cur in scene["lines"]:
            if cur.get("silentLine"):
                prev = None
                continue
            cg = cur.get("cg")
            minimum = 1.20 if isinstance(cg, dict) and cg.get("fadeIn") is not None else 0.0
            pair = prev is not None and id(prev) in measured and id(cur) in measured
            if pair:
                matching = prev.get("speaker") == cur.get("speaker")
                emotional = _emotional(prev, cur, stops, slow_speakers)
                if matching:
                    minimum = max(minimum, same_emo_min_pre if emotional else same_min_pre)
                    target = same_emo_target_net if emotional else same_target_net
                else:
                    minimum = max(minimum, switch_min_pre)
                    target = switch_emo_target_net if emotional else switch_target_net
            changed = _gap(cur, "preGap") < minimum
            if changed:
                cur["preGap"] = minimum
            if pair:
                deficit = target - _net(prev, cur, measured)
                if deficit > 1e-9:
                    # Round up to a millisecond so sample-level offsets cannot undershoot.
                    post = ceil((_gap(prev, "postGap") + deficit) * 1000 - 1e-9) / 1000
                    _pad_post(prev, post, measured[id(prev)]["wavDuration"])
                    changed = True
                (same if matching else switch).append(round(_net(prev, cur, measured), 9))
            adjusted += int(changed)
            prev = cur
    return {"adjusted": adjusted, **_summary(same, switch)}


def _clock(scene):
    return (scene.get("transition") or {}).get("type") == "clock_wipe"


def apply_relaxed_scene_pacing(project, *, default_first_pre=1.65, default_last_post=1.70,
                               clock_min_first_pre=1.75, clock_min_last_post=1.80,
                               ending_last_post=2.90) -> dict:
    """Pad scene edges in place. A clock wipe belongs to the incoming scene."""
    scenes = list(_scenes(project))
    adjusted = 0
    for i, scene in enumerate(scenes):
        first, last = scene["lines"][0], scene["lines"][-1]
        pre, post = default_first_pre, default_last_post
        if _clock(scene):
            pre = max(pre, clock_min_first_pre)
        if _clock(scene) or (i + 1 < len(scenes) and _clock(scenes[i + 1])):
            post = max(post, clock_min_last_post)
        if i == len(scenes) - 1:
            post = max(post, ending_last_post)
        if _gap(first, "preGap") < pre:
            first["preGap"] = pre
            adjusted += 1
        adjusted += int(_pad_post(last, post))
    return {"scenes": len(scenes), "adjusted": adjusted}


def audit_breathing_report(project, facts=None) -> dict:
    """Read-only audit. Report unmeasured pairs separately from timing violations."""
    measured = _measure(project, facts)
    same, switch, same_pre, switch_pre = [], [], [], []
    first_pre, last_post, clocks = [], [], []
    report = {"sameSpeakerIssues": [], "switchIssues": [], "sceneTransitionIssues": [],
              "unmeasuredPairs": []}
    for scene in _scenes(project):
        lines, sid = scene["lines"], scene.get("id")
        first_pre.append(_gap(lines[0], "preGap"))
        last_post.append(_gap(lines[-1], "postGap"))
        issues = report["sceneTransitionIssues"]
        for key, gap in (("firstPreGap", first_pre[-1]), ("lastPostGap", last_post[-1])):
            if gap < 1.4:
                issues.append({"sceneId": sid, "field": key, "seconds": gap})
        if _clock(scene):
            trans = scene["transition"]
            clocks.append(_gap(trans, "duration"))
            if clocks[-1] < 2.2 and trans.get("gentle") is not True:
                issues.append({"sceneId": sid, "field": "clock_wipe", "seconds": clocks[-1]})
        for prev, cur in zip(lines, lines[1:]):
            if prev.get("silentLine") or cur.get("silentLine"):
                continue
            row = {"sceneId": sid, "prevId": prev.get("id"), "lineId": cur.get("id"),
                   "prevSpeaker": prev.get("speaker"), "speaker": cur.get("speaker")}
            if id(prev) not in measured or id(cur) not in measured:
                report["unmeasuredPairs"].append(row)
                continue
            net, pre = round(_net(prev, cur, measured), 9), _gap(cur, "preGap")
            row.update(net=net, preGap=pre, postGap=_gap(prev, "postGap"))
            if prev.get("speaker") == cur.get("speaker"):
                same.append(net)
                same_pre.append(pre)
                if net < 1.45 or pre < .45:
                    report["sameSpeakerIssues"].append(row)
            else:
                switch.append(net)
                switch_pre.append(pre)
                if net < .80:
                    report["switchIssues"].append(row)
    report.update(sameSpeakerPairs=len(same), switchPairs=len(switch))
    for name, values in (("SameNet", same), ("SwitchNet", switch), ("SamePreGap", same_pre),
                         ("SwitchPreGap", switch_pre), ("FirstPreGap", first_pre),
                         ("LastPostGap", last_post), ("ClockDuration", clocks)):
        report["min" + name] = min(values, default=0.0)
        report["median" + name] = median(values) if values else 0.0
    return report
