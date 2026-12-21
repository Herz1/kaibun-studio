"""Read a film manifest and resolve script rows without running production scripts."""
import json
import math
from pathlib import Path
import re
try:
    import tomllib
except ImportError:
    import tomli as tomllib

import core
import nscore
from stage_state_validator import item_field_errors

GAPS = {"。": .92, "、": .56, "……": .62, "！？": 1.16}


def load(path):
    path = Path(path).resolve()
    text = path.read_text(encoding="utf-8-sig")
    try:
        data = (json.loads if path.suffix == ".json" else tomllib.loads)(text)
    except ValueError as e:
        raise ValueError(f"{path}: {e}") from e
    lines = text.splitlines()
    sections = {name: [i for i, line in enumerate(lines) if re.match(rf"\s*\[\[{name}\]\]", line)]
                for name in ("scenes", "items")}

    def check(ok, field, reason="缺失或类型错误"):
        if ok:
            return
        index = re.match(r"(scenes|items)\[(\d+)\]", field)
        offsets = sections[index[1]] if index else []
        start = offsets[int(index[2])] if offsets else 0
        end = min((i for group in sections.values() for i in group if i > start), default=len(lines))
        for key in reversed(re.findall(r"[\w。！？、…]+", field)):
            pos = next((i for i in range(start, end)
                        if re.search(r'(?<!\w)["\x27]?' + key + r'["\x27]?\s*[:=]', lines[i])), None)
            if pos is not None:
                start = pos
                break
        raise ValueError(f"{path}:{start+1}: {field} {reason}")

    check(isinstance(data, dict), "manifest")
    for k in ("id", "revisionOf"):
        if k == "id" or k in data:
            try:
                core.safe_id(data.get(k))
            except ValueError as e:
                check(False, k, str(e))
    for k in ("script", "audio", "settings", "speakers", "longLines", "direction", "pacing", "backgrounds", "cgUrls"):
        check(isinstance(data.setdefault(k, {}), dict), k)
    script = data["script"]
    check(script.get("format") in ("numbered", "kbs", "rows", "revision"), "script.format")
    check(isinstance(script.get("path"), str) and bool(script["path"]), "script.path")
    rules = data["longLines"]
    check(rules.setdefault("mode", "split") in ("split", "join"), "longLines.mode")
    check(isinstance(rules.setdefault("gaps", {}), dict), "longLines.gaps")
    for k, v in rules["gaps"].items():
        check(k in GAPS and type(v) in (int, float) and 0 < v <= 10, "longLines.gaps."+k)
    rules["gaps"] = {**GAPS, **rules["gaps"]}
    for k in ("dialogueStyle", "performancePlugin", "stage", "mixSettings"):
        check(isinstance(data["settings"].get(k, {}), dict), "settings."+k)
    for k in ("dimInactiveActors", "continuousMusic"):
        check(isinstance(data["settings"].get(k, True), bool), "settings."+k)
    version = data["settings"].get("stage", {}).get("itemLayoutVersion", 1)
    check(type(version) is int and version in (1, 2), "settings.stage.itemLayoutVersion")
    check(isinstance(data.get("items", []), list), "items")
    groups = set()
    for i, item in enumerate(data.get("items", [])):
        key = f"items[{i}]"
        check(isinstance(item, dict), key)
        for field in ("id", "fromLine", "toLine"):
            check(isinstance(item.get(field), str) and item[field].strip(), key+"."+field)
        check(item["id"] not in groups, key+".id", "重复道具组")
        groups.add(item["id"])
        for code, field in item_field_errors(item):
            check(False, key+"."+field, code)
    audio = data["audio"]
    check(isinstance(audio.get("sources", []), list), "audio.sources")
    for i, source in enumerate(audio.get("sources", [])):
        check(isinstance(source, dict) and isinstance(source.get("path"), str), f"audio.sources[{i}].path")
    for k in ("segments", "prepared", "mergedPrefix"):
        check(k not in audio or isinstance(audio[k], str), "audio."+k)
    check((path.parent/script["path"]).is_file(), "script.path", "文件不存在")
    for i, source in enumerate(audio.get("sources", [])):
        check((path.parent/source["path"]).is_file(), f"audio.sources[{i}].path", "文件不存在")
    if "segments" in audio:
        check((path.parent/audio["segments"]).is_file(), "audio.segments", "文件不存在")
    for k in ("speakers", "backgrounds", "cgUrls", "zhAnchors"):
        values = data.get(k, {})
        check(isinstance(values, dict) and all(isinstance(x, str) and x for x in values.values()), k)
    check(isinstance(audio.get("files", {}), dict), "audio.files")
    check(isinstance(data.get("cg", []), list), "cg")
    for k in ("cover", "notice", "closing"):
        if k in data:
            check(isinstance(data[k], dict) and isinstance(data[k].get("line"), dict), k+".line")
    if script["format"] != "revision":
        check(isinstance(data.get("scenes"), list) and data["scenes"], "scenes")
    seen = set()
    for i, scene in enumerate(data.get("scenes", [])):
        key = f"scenes[{i}]."
        check(isinstance(scene, dict), key)
        sid = scene.get("id")
        check(isinstance(sid, str) and sid and sid not in seen, key+"id", "缺失或重复")
        seen.add(sid)
        span = scene.get("range")
        check(isinstance(span, list) and len(span) == 2 and all(type(x) in (int, str) for x in span), key+"range")
        bg = scene.get("background")
        check(isinstance(bg, str) and (bg.startswith("/media/") or bg in data["backgrounds"]), key+"background")
        for k in ("transition", "placeTag", "outfits"):
            check(isinstance(scene.get(k, {}), dict), key+k)
        trans = scene.get("transition", {})
        duration = trans.get("duration", 0)
        check(type(duration) in (float, int) and 0 <= duration <= 30, key+"transition.duration")
        for k in ("firstPreGap", "lastPostGap"):
            value = scene.get(k, 0)
            check(type(value) in (int, float) and math.isfinite(value) and value >= 0, key+k)
        for k in ("frames", "overrides", "musicCues", "soundCues"):
            items = scene.get(k, [])
            check(isinstance(items, list) and all(isinstance(x, dict) for x in items), key+k)
            for item in items:
                if k == "frames":
                    roles = item.get("roles")
                    check(isinstance(roles, list) and len(roles) <= 4 and all(isinstance(x, str) for x in roles)
                          and len(set(roles)) == len(roles) and "through" in item, key+"frames")
                if k == "overrides":
                    check("id" in item, key+k)
                if "maxSeconds" in item:
                    check(type(item["maxSeconds"]) in (float, int) and item["maxSeconds"] > 0, key+k+".maxSeconds")
    for i, span in enumerate(data.get("cg", [])):
        check(isinstance(span, dict) and {"code","start","end"} <= span.keys()
              and span["code"] in data["cgUrls"], f"cg[{i}]")
    if "edSequence" in data:
        sequence = data["edSequence"]
        if isinstance(sequence, str):
            check((path.parent / sequence).is_file(), "edSequence", "片尾文件不存在")
            sequence = core.read_json(path.parent / sequence)
        check(isinstance(sequence, dict), "edSequence")
        data["edSequence"] = sequence
    data["_dir"] = path.parent
    return data


def parse_markdown(text, fmt, speakers):
    rows, number, scene, pending = [], None, 0, None
    for lineno, line in enumerate(text.splitlines(), 1):
        if nscore._SCENE.match(line):
            scene += 1
        match = re.match(r"^\s*[-*]?\s*\*\*(\d+)([a-zA-Z]*)\*\*\s*$", line)
        if match:
            number = (int(match[1]), match[2].lower())
            continue
        if fmt == "numbered" and pending and (quote := nscore._QUOTE.match(line)):
            pending["translation"] = quote[1].strip()
            pending = None
            continue
        m = nscore._KBS.match(line.strip()) if fmt == "kbs" else nscore._DRAFT.match(line)
        if not m:
            continue
        if fmt == "numbered" and (number is None or pending):
            raise ValueError(f"台本:{lineno} 缺编号或上一句缺翻译")
        num, suffix = number or (len(rows)+1, "")
        who, _, cue = re.sub(r"[（(]", "(", m[1]).partition("(")
        row = dict(num=num, id=f"s{scene or 1:02}-l{num:03}{suffix}",
                   speaker=speakers.get(who.strip(), who.strip()), cue=cue.rstrip(")）"),
                   text=m[2].strip(), translation=m[3].strip() if fmt == "kbs" else "")
        rows.append(row)
        pending = row if fmt == "numbered" else None
        number = None
    if pending or number or not rows:
        raise ValueError("台本为空或末句不完整")
    return rows


def parse_script(manifest):
    spec = manifest["script"]
    path = manifest["_dir"] / spec["path"]
    if spec["format"] == "rows":
        rows = core.read_json(path)
    else:
        rows = parse_markdown(path.read_text(encoding="utf-8-sig"), spec["format"], manifest["speakers"])
    result = {}
    for i, row in enumerate(rows, 1):
        if spec.get("branch") and row.get("branch") != spec["branch"]:
            continue
        lid = row["id"]
        if lid in result:
            raise ValueError(f"{path}:{i} 重复 id {lid}")
        speaker = manifest["speakers"].get(row["speaker"], row["speaker"])
        result[lid] = dict(row, speaker=speaker, text=row.get("jp", row.get("displayText", row.get("text"))),
                           translation=row.get("zh", row.get("translation", "")))
    return result
