"""Offline preflight for bilingual stage scripts and compiled projects (Python 3.10+)."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

STUDIO = Path(__file__).resolve().parent
SPEECH = re.compile(r"^-\s*\*\*(.+?)[（(]日语语音[）)]\*\*\s*[:：]\s*(.*)$")
SETTING = re.compile(r"^\*?[（(]场景[:：](.*)[）)]\*?$")
STATE = re.compile(r"^<!--\s*stage-state\s*:\s*(.*?)\s*-->$")
FILM_NOTE = re.compile(r"^\*?[（(]立绘状态[:：](.*)[）)]\*?$")
MEDIA_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".avif", ".bmp", ".gif", ".svg"}
ROLE_ID = re.compile(r"[a-z][a-z0-9_-]*$")
ROLE_ALIASES = {
    "producer": ("制作人", "製作人", "プロデューサー", "P"),
    "president": ("天井努", "社长", "社長", "天井社长", "天井社長"),
    "narrator": ("旁白", "ナレーション"),
    "nurse": ("护士", "看護師"),
    "believer": ("信徒", "过激粉丝"),
    "anchor": ("电视主播", "主播", "アナウンサー"),
    "mob_male": ("路人男", "男路人", "男子路人", "路人甲"),
    "mob_female": ("路人女", "女路人", "女子路人", "路人乙"),
    "staff_male": ("男工作人员", "工作人员男", "工作人员", "导播", "摄影师", "场务"),
    "staff_female": ("女工作人员", "工作人员女", "化妆师", "助理", "女助理"),
    "reporter": ("记者", "采访记者", "女记者", "娱乐记者"),
    "fan_male": ("男粉丝", "粉丝男", "男观众", "观众男"),
    "fan_female": ("女粉丝", "粉丝女", "女观众", "观众女"),
    "shopkeeper": ("店主", "老板", "店员", "咖啡店老板"),
    "luca": ("斑鸠路加", "斑鳩ルカ", "路加", "ルカ"),
    "haruki": ("郁田阳希", "郁田はるき", "阳希", "はるき"),
    "hana": ("铃木羽那", "鈴木羽那", "羽那", "はな"),
    "madoka": ("樋口圆香", "樋口円香", "圆香", "円香"),
    "mikoto": ("绯田美琴", "緋田美琴", "美琴"),
}
PLACE_TERMS = {
    "dressing_room": r"楽屋|樂屋|后台休息室|後台休息室|greenroom|dressing.room",
    "backstage": r"舞台裏|舞台袖|后台通道|後台通道|backstage",
    "concert_stage": r"コンサート.*舞台|演出舞台|concert.stage|ステージ",
    "hospital_room": r"病室|病房(?!外)|hospital.room|inpatient.room",
    "hospital_corridor": r"病院の廊下|医院走廊|病房外|hospital.corridor",
    "office": r"事務所|事务所|office",
    "home": r"住[宅家]|(?<![a-z])home(?![a-z])|公寓|寝室|卧室|臥室|bedroom|家中|(?:の|い)部屋|(?:^|[_ -])room(?:$|[_. -])|部屋|luka.room|fan.dark.room",
}
ENTER = {"fade_in", "show"}
EXIT = {"fade_out", "hide"}
CAST_KEYS = ("activeCast", "cast")


def read_json(path, *, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        if default is None:
            raise
        return default


def normalized(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(value)).casefold())


def obj(value):
    return value if isinstance(value, dict) else {}


def objects(value):
    return value if isinstance(value, list) else [value] if isinstance(value, dict) else []


def require_objects(value, name):
    if not isinstance(value, (list, dict)) or any(not isinstance(item, dict) for item in objects(value)):
        raise ValueError(f"{name} 必须为对象或对象数组")


class Roles:
    def __init__(self):
        self.aliases = {normalized(name): role for role, names in ROLE_ALIASES.items()
                        for name in (role, *names)}
        self.groups = dict.fromkeys(("luca", "haruki", "hana"), 8)
        public = STUDIO / "library/public_voices.json"
        extra = read_json(public) if public.is_file() else []
        for item in [*self.characters(), *extra]:
            for name in [item["id"], item.get("name"), item.get("name_zh"),
                         item.get("nameZh"), item.get("short_name"), *item.get("speakers", [])]:
                if name:
                    self.aliases[normalized(name)] = item["id"]
            if idol := item.get("idol_id"):
                limits = (3, 8, 13, 16, 19, 23, 25, 28)
                self.groups[item["id"]] = next((index for index, end in enumerate(limits, 1) if idol <= end), 9)

    @staticmethod
    def characters():
        try:
            import tomllib
        except ModuleNotFoundError:
            try:
                import tomli as tomllib
            except ModuleNotFoundError:
                return []
        config = read_json(STUDIO / "config.json")
        local = STUDIO / "config.local.json"
        if local.is_file():
            config.update(read_json(local))
        root = config.get("eidolon_root")
        source = Path(root) / "characters/characters.toml" if root else None
        if source and source.is_file():
            return tomllib.loads(source.read_text(encoding="utf-8"))["characters"]
        if not root:
            from core import characters
            from voice_routing import CHINESE_SHORT
            return [dict(id=row['id'], name=row['name'], name_zh=row['nameZh'],
                         idol_id=row['idolId'], short_name=CHINESE_SHORT.get(row['id'], row['short']))
                    for row in characters()]
        return []

    def known(self, value):
        return self.aliases.get(normalized(value))

    def resolve(self, value):
        if not isinstance(value, str):
            return None
        role = self.known(value)
        if role:
            return role
        value = normalized(value)
        return value if ROLE_ID.fullmatch(value) else None

    def require(self, value):
        role = self.resolve(value)
        if not role:
            raise ValueError(f"无法识别角色 {value!r}")
        return role

    def members(self, value, *, allow_id=False):
        if not isinstance(value, list):
            raise ValueError("cast / activeCast / hidden 必须为数组")
        members = {}
        for entry in value:
            data = entry if isinstance(entry, dict) else {"character": entry}
            identity = data.get("character", data.get("idol"))
            role = self.require(data["id"] if allow_id and identity is None and "id" in data else identity)
            if role == "narrator" or role in members:
                raise ValueError(f"在场名单含旁白或重复角色 {role}")
            if "hidden" in data and not isinstance(data["hidden"], bool):
                raise ValueError(f"{role}.hidden 必须为布尔值")
            if "actorCues" in data:
                require_objects(data["actorCues"], f"{role}.actorCues")
            members[role] = data
        return members


def place(value):
    value = unicodedata.normalize("NFKC", str(value or "")).casefold()
    for kind, pattern in PLACE_TERMS.items():
        if re.search(pattern, value):
            return kind
    return None


class Backgrounds:
    def __init__(self, catalog, asset_root, mapping, project_id=None):
        entries = read_json(catalog, default=[]) if not isinstance(catalog, list) else catalog
        if not isinstance(entries, list) or not isinstance(mapping, dict):
            raise ValueError("背景目录必须为数组，背景映射必须为对象")
        self.by_name = {normalized(e["name"]): e["url"] for e in entries}
        self.by_url = {e["url"]: e["name"] for e in entries}
        self.asset_root = asset_root.resolve()
        self.mapping = {normalized(k): v for k, v in mapping.items()}
        self.aliases = {}
        for entry in entries:
            self.alias(entry["name"], entry["url"])
            self.alias(Path(entry["url"]).name, entry["url"])
        if project_id:
            shared = self.asset_root / "library/shared"
            if not re.fullmatch(r"[\w-]+", project_id):
                raise ValueError("无效的工程 ID")
            for asset in (shared / project_id).rglob("*"):
                if asset.suffix.lower() in {".png", ".jpg", ".jpeg"} and asset.is_file():
                    url = "/media/" + asset.relative_to(self.asset_root).as_posix()
                    for key in (asset.name, asset.stem, asset.relative_to(shared / project_id).as_posix()):
                        self.alias(key, url)

    def alias(self, key, url):
        self.aliases.setdefault(normalized(key), set()).add(url)

    def canonical(self, value):
        if not isinstance(value, str):
            return value
        matches = self.aliases.get(normalized(value), set())
        if len(matches) > 1:
            raise ValueError(f"素材名称有歧义，请指定完整路径：{value}")
        if matches:
            return next(iter(matches))
        return "/media/" + value if value.startswith("library/") else value

    def path(self, url):
        if not isinstance(url, str) or not url:
            return None
        original = url
        url = unquote(url)
        if any(c in url for c in "\\:\x00?#"):
            return None
        if url.startswith("/media/"):
            if self.asset_root == STUDIO:
                from core import asset_path
                try:
                    path = asset_path(original)
                except ValueError:
                    return None
                return path if path.suffix.lower() in MEDIA_EXTENSIONS else None
            relative = url[7:]
        elif url.startswith("/"):
            return None
        else:
            relative = url
        path = (self.asset_root / relative).resolve()
        return path if path.is_relative_to(self.asset_root) and path.suffix.lower() in MEDIA_EXTENSIONS else None

    def installed(self, url):
        path = self.path(url)
        if path is not None and path.is_file():
            return path
        return None

    def resolve(self, name, binding=None, *, compiled=False, scene_name=None):
        """Return the chosen asset and an explanation if the choice would fail preflight."""
        venue = place(scene_name)
        expected_kind = venue if venue in {"backstage", "dressing_room", "concert_stage"} else place(name)
        mapping = self.mapping.get(normalized(name))
        mapped = obj(mapping).get("url") if isinstance(mapping, dict) else mapping
        named = self.by_name.get(normalized(name))
        selected = binding if compiled or binding is not None else (mapped if normalized(name) in self.mapping else named or name)
        if not compiled:
            try:
                selected = self.canonical(selected)
            except ValueError as error:
                return selected, str(error)
        if not selected:
            return selected, f"背景 {name!r} 为空或没有显式绑定"
        if not isinstance(selected, str):
            return None, f"背景 {name!r} 的绑定必须为图片路径"
        if not selected.startswith("/media/"):
            return selected, f"找不到可渲染的本机背景 {selected}（场景声明 {name!r}）"
        catalog_name = self.by_url.get(selected)
        asset_kind = place(catalog_name or Path(selected).stem)
        declared_venue = expected_kind in {"backstage", "dressing_room", "concert_stage"}
        physical_kind = place(Path(selected).name)
        if declared_venue and physical_kind in {"office", "home"} and not catalog_name:
            return selected, f"{name!r} 与实际素材位置冲突（{selected}）"
        declared_kind = obj(mapping).get("kind") if self.canonical(mapped) == selected else None
        if expected_kind and (asset_kind or declared_kind) != expected_kind:
            return selected, f"{name!r} 要求 {expected_kind}，实际为 {catalog_name or asset_kind or '语义未登记'}（{selected}）"
        if named and catalog_name and named != selected and mapped != selected:
            return selected, f"{name!r} 已有目录绑定 {named}，实际选择了 {catalog_name!r}（{selected}）"
        if not self.installed(selected):
            return selected, f"找不到本机背景 {selected}（场景声明 {name!r}）"
        return selected, None


@dataclass
class Beat:
    id: str
    data: dict
    source_line: int | None = None
    note: str = ""


@dataclass
class Scene:
    id: str
    data: dict
    beats: list[Beat] = field(default_factory=list)
    source_line: int | None = None


def stage_tags(text):
    decoder = json.JSONDecoder()
    while (start := text.find("[")) >= 0:
        key = re.match(r"\[([^:\]：]+)(?:[:：]\s*|\])", text[start:])
        if not key:
            raise ValueError("舞台指令缺少右方括号")
        end = start + key.end()
        if text[end - 1] == "]":
            yield key[1].strip(), ""
        elif text[end:end+1] in ("{", "["):
            value, consumed = decoder.raw_decode(text[end:])
            close = end + consumed
            while text[close:close+1].isspace():
                close += 1
            if text[close:close+1] != "]":
                raise ValueError("JSON 舞台指令缺少闭合方括号")
            end = close + 1
            yield key[1].strip(), value
        else:
            close = text.find("]", end)
            if close == -1:
                raise ValueError("舞台指令缺少右方括号")
            yield key[1].strip(), text[end:close].strip()
            end = close + 1
        text = text[end:]


def shorthand_cues(value, roles):
    if not isinstance(value, str):
        require_objects(value, "调度")
        return objects(value)
    cues = []
    for token in re.split(r"[,，\s]+", value):
        parts = token.split(":")
        role = roles.require(parts.pop(0)) if len(parts) > 1 and parts[0] not in {"pan", "outfit"} else None
        command = parts[0]
        if command in {"hide", "show"}:
            cue = {"hidden": command == "hide"}
        elif command in {"outfit", "pan"}:
            continue
        else:
            cue = {"preset": command}
        if role:
            cue["character"] = role
        cues.append(cue)
    return cues


def apply_tags(data, text, roles):
    for key, value in stage_tags(text):
        if key == "调度":
            data.setdefault("actorCues", []).extend(shorthand_cues(value, roles))
        elif key in {"手机消息", "手机通话", "通知"}:
            title = value.partition("|")[0].strip() if isinstance(value, str) else ""
            data["phoneChat"] = {"title": title} if isinstance(value, str) else value
        elif key == "独白":
            data["monologue"] = True
            data["addressee"] = "self"
        elif key == "对":
            data["addressee"] = parse_addressee(value, roles)
        elif key in {"CG", "道具"}:
            data["cg" if key == "CG" else "prop"] = value
        elif key in {"状态", "舞台状态"}:
            if not isinstance(value, dict):
                raise ValueError("舞台状态必须为 JSON 对象")
            data.update(value)
        elif key == "在场":
            data["activeCast"] = value if isinstance(value, list) else value.split(",") if value else []


def draft_actors(value):
    if not value.startswith("[") or not value.endswith("]"):
        raise ValueError("ActiveCast / Hidden 须写作 [...]")
    members = []
    for token in re.split(r",\s*(?![^()]*\))", value[1:-1]):
        if not token.strip():
            continue
        match = re.fullmatch(r"\s*([^(),]+?)\s*(?:\(([^()]*)\))?\s*", token)
        if not match:
            raise ValueError(f"无法解析在场角色 {token}")
        member = {"character": match[1]}
        for detail in (match[2] or "").split(","):
            detail = detail.strip()
            if not detail:
                continue
            if detail in ("waist", "knees", "full", "chest"):
                member["framing"] = detail
            elif detail.startswith(("stand/", "stand_costume/")):
                member["outfit"] = detail
            elif detail == "silhouette":
                member["type"] = detail
            elif detail == "center":
                member["x"] = .5
            else:
                start, arrow, end = detail.partition("->")
                member["x"] = float(start)
                if arrow:
                    member["toX"] = float(end)
        members.append(member)
    return members


def draft_state(text):
    initial = re.match(r"(?:`[^`]*`|(?!->)[^`])*", text)
    text = initial[0]
    data = {}
    for key, value in re.findall(r"\x60(BG|ActiveCast|Hidden|Posture|PhoneUI|CG)=(.*?)\x60", text):
        # Later prose describes a future cut, which the actual line cues or
        # structured line states must implement.
        if key == "BG":
            data.setdefault("background", value)
        elif key in {"ActiveCast", "Hidden"}:
            data.setdefault("activeCast" if key == "ActiveCast" else "hidden", draft_actors(value))
        elif key == "Posture":
            data.setdefault("posture", json.loads(value))
        elif key == "PhoneUI":
            data.setdefault("phoneUI", value)
        elif key == "CG" and "(hideCast:true)" in value:
            data.setdefault("cg", {"url": value.split(" (", 1)[0], "hideCast": True})
    return data


def state_declaration(text_line):
    if match := STATE.fullmatch(text_line):
        value = json.loads(match[1])
        if not isinstance(value, dict):
            raise ValueError("stage-state 必须为 JSON 对象")
        return value.pop("scope", "scene"), value
    if re.match(r"^<!--\s*stage-state\b", text_line):
        raise ValueError("stage-state 注释格式错误")
    if "（状态机约束：" in text_line:
        return "draft", draft_state(text_line)
    return None


def parse_script(text, roles):
    scenes = []
    scene = Scene("", {})
    pending = {}
    note = ""
    for number, raw in enumerate(text.splitlines(), 1):
        text_line = raw.strip()
        try:
            if re.match(r"^\*\*【(?:序幕|第.+?幕|尾声).*?】\*\*$|^###\s*分场", text_line):
                if scene.beats:
                    scenes.append(scene)
                if pending:
                    raise ValueError("分场前的逐句状态没有对应台词")
                scene = Scene("", {"name": text_line}, source_line=number)
                note = ""
            elif match := SETTING.fullmatch(text_line):
                if scene.beats:
                    scenes.append(scene)
                    scene = Scene("", {})
                scene.source_line = number
                scene.data["backgroundName"] = match[1].split("[", 1)[0].strip()
                apply_tags(scene.data, match[1], roles)
            elif declaration := state_declaration(text_line):
                scope, value = declaration
                if scope == "draft":
                    scope = "line" if scene.beats else "scene"
                if scope == "line":
                    pending.update(value)
                elif scope == "scene" and not scene.beats:
                    scene.data.update(value)
                else:
                    raise ValueError("scene 状态须放在首句前，逐句更新须声明 scope=line")
            elif match := FILM_NOTE.fullmatch(text_line):
                note = match[1]
                if not scene.beats:
                    scene.data["stagingNotes"] = note
            elif match := SPEECH.fullmatch(text_line):
                data = {"speaker": roles.require(match[1]), "text": match[2], **pending}
                apply_tags(data, match[2], roles)
                scene.beats.append(Beat("", data, number, note))
                pending = {}
                note = ""
            elif "【中文对照】" in text_line and scene.beats:
                translation = text_line.split("】**", 1)[-1].lstrip("：: ")
                scene.beats[-1].data["translation"] = translation
                apply_tags(scene.beats[-1].data, translation, roles)
            elif text_line.strip("* ").startswith("["):
                apply_tags(pending, text_line.strip("* "), roles)
        except (ValueError, TypeError) as error:
            raise InputError(str(error), number) from error
    if pending:
        raise InputError("逐句状态没有对应台词", number)
    if scene.beats:
        scenes.append(scene)
    if not scenes:
        raise InputError("未找到分场及中日台词", 1)
    for index, scene in enumerate(scenes, 1):
        scene.id = f"act-{index:03}"
        scene.source_line = scene.source_line or scene.beats[0].source_line
        for offset, beat in enumerate(scene.beats, 1):
            beat.id = f"e-{index:03}-{offset:04}"
    return scenes


class InputError(ValueError):
    def __init__(self, message, source_line=None):
        super().__init__(f"第 {source_line} 行：{message}" if source_line else message)
        self.source_line = source_line


def parse_project(project):
    if not isinstance(project, dict) or not isinstance(project.get("scenes"), list) or not project["scenes"]:
        raise InputError("工程须提供非空 scenes 数组")
    scenes = []
    for index, scene in enumerate(project["scenes"]):
        if not isinstance(scene, dict) or not isinstance(scene.get("id"), str) or not scene["id"]:
            raise InputError(f"scenes[{index}] 缺少场景 ID")
        lines = scene.get("lines")
        if not isinstance(lines, list) or (not lines and "edSequence" not in scene):
            raise InputError(f"{scene['id']} 须提供非空 lines 数组")
        beats = []
        for offset, line in enumerate(lines):
            if not isinstance(line, dict) or not isinstance(line.get("id"), str) or not line["id"]:
                raise InputError(f"{scene['id']}.lines[{offset}] 缺少句 ID")
            beats.append(Beat(line["id"], line, line.get("sourceLine")))
        scenes.append(Scene(scene["id"], scene, beats, scene.get("sourceLine")))
    scene_ids = [scene.id for scene in scenes]
    beat_ids = [beat.id for scene in scenes for beat in scene.beats]
    if len(set(scene_ids)) != len(scene_ids) or len(set(beat_ids)) != len(beat_ids):
        raise InputError("工程包含重复 scene ID 或 line ID")
    return scenes


def cue_roles(data, roles, fallback=None):
    if "actorCues" not in data or data["actorCues"] is None:
        return []
    require_objects(data["actorCues"], "actorCues")
    result = []
    for cue in objects(data["actorCues"]):
        if "hidden" in cue and not isinstance(cue["hidden"], bool):
            raise ValueError("actorCues.hidden 必须为布尔值")
        preset = cue.get("preset", "")
        if not isinstance(preset, str):
            raise ValueError("actorCues.preset 必须为字符串")
        role = roles.require(cue["character"]) if cue.get("character") else fallback
        result.append((role, cue))
    return result


def action(cue):
    preset = cue.get("preset", "")
    if preset in ENTER or preset.startswith("enter_"):
        return "enter"
    if preset in EXIT or preset.startswith("exit_"):
        return "exit"
    if cue.get("hidden") is True:
        return "hide"
    if cue.get("hidden") is False:
        return "enter"
    return None


def visibility_commands(data, roles, speaker=None, cast=()):
    hidden = set(roles.members(data["hidden"])) if "hidden" in data else set()
    if data.get("hideSpeakerModel") is True and speaker:
        hidden.add(speaker)
    shown = set()
    exits = set()
    if "show" in data:
        shown.update(roles.members(data["show"]))
    if "exit" in data:
        exits.update(roles.members(data["exit"]))
    for role, cue in cue_roles(data, roles, speaker):
        for target in [role] if role else cast:
            change = action(cue)
            if change == "enter":
                hidden.discard(target)
                exits.discard(target)
                shown.add(target)
            elif change == "hide":
                shown.discard(target)
                exits.discard(target)
                hidden.add(target)
            elif change == "exit":
                shown.discard(target)
                exits.add(target)
    return hidden, shown, exits


def legacy_windows(scene, roles):
    """Replay the compiler's four-slot cast for auditing unannotated scripts."""
    def needed(data):
        speaker = data.get("speaker")
        return list(dict.fromkeys(
            ([speaker] if speaker and speaker != "narrator" else [])
            + list(roles.members(data.get("cast", [])))
            + [r for r, _ in cue_roles(data, roles) if r and r != "narrator"]
        ))

    required = [needed(beat.data) for beat in scene.beats]
    ordered = list(dict.fromkeys(needed(scene.data) + [role for names in required for role in names]))
    groups = roles.groups
    window = ordered[:4]
    recent = []
    for beat, names in zip(scene.beats, required):
        speaker = beat.data["speaker"]
        if any(role not in window for role in names):
            partners = [r for r in ordered if r != speaker and speaker in groups and groups.get(r) == groups[speaker]]
            desired = list(dict.fromkeys([*names, *recent[-1:], *partners, *reversed(recent), *window]))[:4]
            window = [r for r in window if r in desired] + [r for r in desired if r not in window]
        if speaker != "narrator":
            recent = [r for r in recent if r != speaker] + [speaker]
        yield {r: {"character": r} for r in window}


def renderer_visible(members, line, roles):
    cues = cue_roles(line, roles)
    visible = set()
    for role, member in members.items():
        merged = dict(member)
        for target, cue in cue_roles(member, roles):
            if target is None or target == role:
                merged.update(cue)
        for target, cue in cues:
            if target is None and action(cue):
                target = line.get("speaker")
            if target is None or target == role:
                merged.update(cue)
        preset = merged.get("preset")
        if merged.get("hidden") is True and preset not in {"enter_left", "enter_right", "fade_in"}:
            continue
        if "fromAlpha" in merged or "toAlpha" in merged:
            start = alpha(merged.get("fromAlpha", 1), 1)
            end = alpha(merged.get("toAlpha", start), start)
            if max(start, end) <= 0:
                continue
        visible.add(role)
    return visible


def alpha(value, default):
    try:
        number = float(value) if value is not None else 0
        return number if math.isfinite(number) else default
    except (TypeError, ValueError):
        return default


def parse_addressee(value, roles):
    if value == "self":
        return value
    if isinstance(value, str) and value.startswith("phone:"):
        return "phone:" + roles.require(value[6:])
    return roles.require(value)


def validate_phone(panel, roles):
    if panel is None:
        return
    if not isinstance(panel, dict) or panel.get("mode") not in ("chat", "lockscreen", "call-log", "incoming-call"):
        raise ValueError("phone.mode 无效")
    def role(value, field):
        if not isinstance(value, str) or not ROLE_ID.fullmatch(value) or roles.resolve(value) != value:
            raise ValueError(f"{field} 须为角色 ID")
    role(panel.get("owner"), "phone.owner")
    if "thread" in panel and not isinstance(panel["thread"], str):
        raise ValueError("phone.thread 须为字符串")
    if panel.get("theme", "dark") not in ("dark", "light"):
        raise ValueError("phone.theme 须为 dark 或 light")
    status = panel.get("statusBar", {})
    if not isinstance(status, dict):
        raise ValueError("phone.statusBar 须为对象")
    battery = status.get("battery", 100)
    if type(battery) is not int or not 0 <= battery <= 100:
        raise ValueError("phone.statusBar.battery 须为 0–100 的整数")
    if type(status.get("silent", False)) is not bool or not isinstance(status.get("time", ""), str):
        raise ValueError("phone.statusBar 的 time 或 silent 无效")
    for key in ("messages", "calls", "notifications"):
        rows = panel.get(key, [])
        if not isinstance(rows, list):
            raise ValueError(f"phone.{key} 须为数组")
        for index, row in enumerate(rows):
            field = f"phone.{key}[{index}]"
            if not isinstance(row, dict):
                raise ValueError(f"{field} 须为对象")
            if key != "notifications":
                role(row.get("from"), field + ".from")
            for name in ("time", "textZh", "text", "title"):
                if name in row and not isinstance(row[name], str):
                    raise ValueError(f"{field}.{name} 须为字符串")
            for name in ("read", "missed"):
                if name in row and type(row[name]) is not bool:
                    raise ValueError(f"{field}.{name} 须为布尔值")
            if "appearAt" in row:
                at = row["appearAt"]
                if type(at) not in (int, float) or not math.isfinite(at) or at < 0:
                    raise ValueError(f"{field}.appearAt 须为非负秒数")
            if "count" in row and (type(row["count"]) is not int or row["count"] < 1):
                raise ValueError(f"{field}.count 须为正整数")


def phone_senders(data, roles, *, fallback=None, include_phone=True):
    remote = set()
    panel = obj(data.get("phone"))
    if include_phone and panel.get("mode"):
        owner = roles.require(panel.get("owner"))
        for key in ("messages", "calls"):
            entries = panel.get(key, [])
            if not isinstance(entries, list):
                raise ValueError(f"phone.{key} 必须为数组")
            remote.update(roles.require(obj(entry).get("from")) for entry in entries)
        remote.discard(owner)
    declared = "remoteActors" in data
    if declared:
        remote.update(roles.members(data["remoteActors"]))
    phone = data.get("phoneChat")
    notice = obj(data.get("noticeCard"))
    if data.get("phoneMode") and not declared and phone is None and fallback:
        return remote | ({fallback} - {"narrator"})
    if phone is None and not declared and not notice.get("sender") and notice.get("title") != "通知":
        return remote
    card = obj(phone) or notice
    if "remoteActors" in card:
        declared = True
        remote.update(roles.members(card["remoteActors"]))
    for key in ("sender", "from", "remoteActor"):
        if card.get(key):
            remote.add(roles.require(card[key]))
    if title := roles.known(card.get("title")):
        remote.add(title)
    messages = card.get("messages", phone if isinstance(phone, list) else [])
    if not isinstance(messages, list):
        raise ValueError("phoneChat.messages 必须为数组")
    local = set()
    for item in messages:
        message = obj(item)
        sender = message.get("sender") or message.get("character") or message.get("from")
        role = roles.require(sender) if sender else roles.resolve(message.get("name"))
        if role:
            (local if message.get("side") == "right" else remote).add(role)
    if not remote and not declared and fallback and fallback != "narrator" and fallback not in local:
        remote.add(fallback)
    return remote - {"narrator"}


def legacy_intent(beat):
    """Extract only concrete offscreen and exit cues from legacy stage directions."""
    data = beat.data
    text = data.get("text", "")
    note = beat.note
    exits = set()
    if data.get("speaker") == "narrator":
        clauses = re.split(r"[。！？.!?\n]", text)
        for role, names in ROLE_ALIASES.items():
            if role == "narrator":
                continue
            if any(re.search(re.escape(name) + r"(?:は|が|什么也没说|什么都没说|默默|转身)?"
                             r"[^。]{0,20}(?:立ち去|退場|去って|离去|離去|退场|走了)", clause)
                   for clause in clauses for name in names):
                exits.add(role)
    cut = None
    if re.search(r"门缝|ドアの隙間", note) and re.search(r"病|熟睡", note):
        cut = {data["speaker"]}
    offscreen = set()
    if re.search(r"门外.*呼喊|隔着门板.*传来", note):
        offscreen.add("producer")
    arrival = {"producer"} if re.search(r"拉开门.*制作人|打开门.*制作人", note) else set()
    return exits, cut, offscreen, arrival


def standing_allowed(data):
    return (obj(data.get("posture")).get("producer") in ("standing", "recovered")
            or data.get("allowProducerStanding") is True)


def is_bedridden(data):
    posture = data.get("posture")
    return (data.get("bedridden") is True or data.get("producerBedridden") is True
            or str(obj(posture).get("producer", posture)).casefold() in {"bedridden", "bedridden_hidden"}
            or bool(re.search(r"制作人.{0,12}(?:卧床|病床上)|制作人住院卧床", str(data.get("stagingNotes", "")))))


def named_cast(data, roles, allow_id=False):
    return next((roles.members(data[key], allow_id=allow_id) for key in CAST_KEYS if key in data), None)


def hidden_by_cg(scene, line, backgrounds):
    value = line.get("cg", scene.get("cg"))
    cg = value if isinstance(value, dict) else {"url": value}
    return bool(cg.get("url") and cg.get("hideCast") is not False and backgrounds.installed(cg["url"]))


def crowd_silhouette(role, member):
    return (role == "producer" or member.get("id") == "producer"
            or member.get("silhouette") or member.get("type") == "silhouette")


def single_actor_scene(project, scene, roster):
    if scene.data.get("crowdMode") == "single":
        return True
    cast = roster or {b.data.get("speaker"): {} for b in scene.beats}
    count = sum(1 for r, m in cast.items() if r and r != "narrator" and not crowd_silhouette(r, m))
    threshold = obj(project.get("stage")).get("crowdThreshold")
    return count > (alpha(threshold, 5) if threshold is not None else 5)


def single_actor_members(roster, active, speaker, allowed):
    # Mirror singleActorCast: only this line's explicit snapshot can add listeners.
    pool = dict(roster or {})
    for role, member in active.items():
        pool[role] = {**pool.get(role, {}), **member}
    if allowed is not None:
        active = {r: m for r, m in active.items() if r in allowed}
    speaker_member = pool.get(speaker, {"character": speaker})
    keep = {r: pool[r] for r in active if not pool[r].get("hidden") and crowd_silhouette(r, pool[r])}
    if speaker != "narrator" and (allowed is None or speaker in allowed) and not speaker_member.get("hidden"):
        keep[speaker] = speaker_member
    if crowd_silhouette(speaker, speaker_member):
        for r in active:
            if not pool[r].get("hidden") and not crowd_silhouette(r, pool[r]):
                keep[r] = pool[r]
                break
    return keep


def frame_limit(scene, line, global_limit, ceiling=4):
    if type(global_limit) is not int or not 1 <= global_limit <= ceiling:
        raise ValueError("maxVisible 必须为 1–4 的整数")
    limit = global_limit
    for data in (scene, line):
        value = data.get("maxVisible", global_limit)
        if type(value) is not int or not 1 <= value <= ceiling:
            raise ValueError("maxVisible 必须为 1–4 的整数")
        limit = min(limit, value)
        description = " ".join(str(data.get(key, "")) for key in ("name", "stagingNotes", "shotType", "camera"))
        if data.get("voyeur") is True or re.search(r"voyeur|偷窥|偷窺|覗き見", description, re.I):
            limit = min(limit, 3)
    return limit


class Validator:
    def __init__(self, roles, backgrounds, *, compiled, max_visible, project=None, reference=None, compiling=False):
        self.compiling = compiling
        self.roles = roles
        self.backgrounds = backgrounds
        self.compiled = compiled
        self.ceiling = 6 if (project or {}).get('stylePreset')=='narcissuu' and project.get('format')=='story' else 4
        self.max_visible = frame_limit(project or {}, {}, max_visible,self.ceiling)
        self.reference = reference or {}
        self.issues = []
        self.departed = set()
        self.previous_departed = set()
        self.phone_remote = set()
        self.npc = set(read_json(STUDIO / "library/silhouettes.json", default={}))
        self.project = project or {}

    def issue(self, code, scene, message, beat=None, **evidence):
        result = {"code": code, "scene_id": scene.id, "message": message}
        if beat is not None:
            result["line_id"] = beat.id
        source_line = beat.source_line if beat is not None else scene.source_line
        if source_line is not None:
            result["source_line"] = source_line
        result.update(evidence)
        self.issues.append(result)

    def background(self, scene, name, binding, beat=None):
        selected, error = self.backgrounds.resolve(name, binding, compiled=self.compiled, scene_name=scene.data.get("name"))
        if error:
            self.issue("ERR_BG_MISSING_OR_MISMATCH", scene, error, beat,
                       background_name=name, background=selected)
        return place(name) or place(self.backgrounds.by_url.get(selected)) or place(Path(selected).stem if isinstance(selected,str) else "")

    def frame_members(self, scene, beat, render_cast, auto_npc):
        # stageCast starts from the closest snapshot, or the scene/NPC cast. A
        # fade-out is visible on its own line and takes effect on the next line.
        members = render_cast or {}
        first = 0
        index = scene.beats.index(beat)
        for i in range(index, -1, -1):
            if "activeCast" in scene.beats[i].data:
                first = i
                members = self.roles.members(scene.beats[i].data["activeCast"])
                break
        else:
            if auto_npc:
                actor = beat.data["speaker"]
                members = {actor: {"character": actor}}
        members = dict(members)
        hidden = {r for r, m in members.items() if m.get("hidden")}
        if "activeCast" not in beat.data:
            for previous in scene.beats[first:index + 1]:
                for role, cue in cue_roles(previous.data, self.roles, previous.data.get("speaker")):
                    change = action(cue)
                    if change == "enter":
                        hidden.discard(role)
                        if role in (render_cast or {}):
                            members.setdefault(role, render_cast[role])
                    elif change == "hide" or (change == "exit" and previous is not beat):
                        hidden.add(role)
        return {r: {**m, "hidden": False} for r, m in members.items() if r not in hidden}

    def phone_panel(self, scene, value, beat=None):
        try:
            validate_phone(value, self.roles)
            return value
        except ValueError as error:
            self.issue("ERR_INVALID_PHONE_STATE", scene, str(error), beat)
            return None

    def validate_scene(self, scene):
        data = scene.data
        roles = self.roles
        ref = self.reference.get(scene.id) or self.reference.get(scene.id.rsplit("-", 1)[0])
        intent = (ref and ref.data.get("backgroundName")) or data.get("backgroundName")
        if not intent:
            hints = (data.get("stagingNotes"), data.get("name"))
            intent = next((hint for hint in hints if isinstance(hint, str) and place(hint)), "")
        scene_bg = data.get("background", "" if self.compiled else None)
        if "background" in data and scene_bg is None:
            scene_bg = ""
        scene_kind = self.background(scene, intent, scene_bg) if scene.beats or "edSequence" not in data else None
        self.crowd_enabled = self.compiled and data.get("crowdMode") != "normal" and (
            data.get("crowdMode") == "single" or obj(self.project.get("stage")).get("singleActorWhenCrowded") is True)
        active_cast = named_cast(data, roles, self.crowd_enabled)
        render_cast = roles.members(data["cast"], allow_id=self.crowd_enabled) if self.compiled and "cast" in data else None
        self.single_actor = self.crowd_enabled and single_actor_scene(self.project, scene, render_cast)
        legacy = active_cast is None and not self.compiled
        windows = iter(legacy_windows(scene, roles)) if legacy else None
        if not data.get("continuation"):
            self.phone_remote.clear()
            self.previous_departed, self.departed = (set() if "activeCast" in data else self.departed), set()
        hidden, shown, exits = visibility_commands(data, roles, cast=active_cast or ())
        hidden.update(r for r, member in (active_cast or {}).items() if member.get("hidden") is True and r not in shown)
        self.planned = active_cast
        if self.planned is not None:
            self.planned = {r: member for r, member in self.planned.items() if r not in hidden}
            self.planned.update({r: {} for r in shown if r not in self.planned})
        self.bedridden = is_bedridden(data) or is_bedridden(self.project)
        self.standing_allowed = standing_allowed(data)
        self.departed.difference_update(shown)
        self.previous_departed.difference_update(shown)
        self.departed.update(hidden | exits)
        self.scene_phone = self.phone_panel(scene, data.get("phone"))
        self.phone_remote.update(phone_senders(data, roles, include_phone=False))
        ref_beats = {beat.id: beat for beat in ref.beats} if ref else {}
        for beat in scene.beats:
            reference = ref_beats.get(beat.id)
            try:
                self.validate_beat(scene, beat, active_cast, render_cast,
                                   next(windows) if windows else None, scene_kind, intent, reference)
            except (TypeError, ValueError) as error:
                self.issue("ERR_INVALID_STAGE_STATE", scene, str(error), beat)

    def validate_beat(self, scene, beat, scene_cast, render_cast, legacy, scene_kind, intent, reference):
        data, line = scene.data, beat.data
        roles = self.roles
        speaker = roles.require(line.get("speaker", "narrator"))
        line_cast = named_cast(line, roles, self.crowd_enabled)
        if self.project.get("strictStageState") and "activeCast" not in line:
            self.issue("ERR_ACTIVE_CAST_UNDECLARED", scene, "严格工程的每一句均须提供 activeCast 快照", beat)
        snapshot = line_cast if line_cast is not None else self.planned
        if snapshot is None and not self.single_actor:
            self.issue("ERR_ACTIVE_CAST_UNDECLARED", scene, "须显式声明在场角色（允许空数组）", beat)
        source = reference if reference and reference.data["speaker"] == speaker else beat
        narrated_exits, cut, offscreen, arrival = legacy_intent(source)
        hidden, shown, exits = visibility_commands(line, roles, speaker, scene_cast or ())
        hidden.update(r for r, member in (line_cast or {}).items() if member.get("hidden") is True and r not in shown)
        if arrival and (render_cast is not None or legacy is not None):
            self.phone_remote.difference_update(arrival)
        self.departed.difference_update(shown)
        self.previous_departed.difference_update(shown)
        self.departed.update(hidden | narrated_exits)
        self.phone_remote.difference_update(shown)
        self.phone_remote.update(offscreen)
        marked_phone = line.get("phoneMode") or data.get("phoneMode") or "phoneChat" in line or "phoneChat" in data or obj(line.get("noticeCard")).get("title") == "通知"
        panel = self.phone_panel(scene, line["phone"], beat) if "phone" in line else self.scene_phone
        marked_phone = marked_phone or obj(panel).get("mode")
        remote = phone_senders(line, roles, fallback=speaker, include_phone=False)
        if not phone_senders(data, roles, include_phone=False) and (not data.get("phoneMode") or speaker not in (snapshot or {})):
            remote.update(phone_senders(data, roles, fallback=speaker, include_phone=False))
        self.phone_remote.update(remote)
        senders = phone_senders({"phone": panel}, roles)
        remote = self.phone_remote | senders

        current_cast = snapshot or {}
        if self.compiled and "activeCast" in line:
            visible = renderer_visible({r: m for r, m in current_cast.items() if not m.get("hidden")}, line, roles)
        elif render_cast is not None:
            visible = renderer_visible(render_cast, line, roles)
        elif legacy is not None and snapshot is None:
            visible = renderer_visible(legacy, line, roles)
        else:
            hidden_members = {role for role, member in current_cast.items() if member.get("hidden") is True}
            visible = (set(current_cast) | shown) - hidden - (hidden_members - shown)
            # In a declarative scene, inherited membership does not undo a hide or exit.
            # A new explicit snapshot that contains an exited role is contradictory.
            if line_cast is None and beat is not scene.beats[0]:
                visible -= self.departed - narrated_exits
        if snapshot is not None:
            self.planned = {**snapshot, **{r: {} for r in shown if r not in snapshot}}
        auto_npc = self.compiled and "activeCast" not in line and speaker in self.npc and data.get("npcMode") != "cast"
        if auto_npc:
            visible = renderer_visible({speaker: {"character": speaker}}, line, roles)

        by_cg = hidden_by_cg(data, line, self.backgrounds)
        cg = line.get("cg", data.get("cg"))
        full_cover = line.get("hideCast", data.get("hideCast")) is True
        single = self.single_actor and not by_cg and not full_cover
        if single:
            active = line_cast if "activeCast" in line else {}
            private = line.get("privateCast", data.get("privateCast"))
            allowed = roles.members(private) if private is not None else None
            current_cast = single_actor_members(render_cast, active, speaker, allowed)
            visible = renderer_visible(current_cast, line, roles)
        unmasked = visible
        visible = set() if by_cg or full_cover else visible
        explicit_contract = line_cast is not None or "activeCast" in data
        compare_cast = (render_cast is not None and explicit_contract) or (auto_npc and snapshot is not None)
        if (compare_cast or single) and not by_cg and not full_cover:
            expected = {r for r, member in current_cast.items() if member.get("hidden") is not True}
            expected = (expected if single or "activeCast" in line else expected | shown) - self.departed
            if visible != expected:
                self.issue("ERR_ACTIVE_CAST_RENDER_MISMATCH", scene, "逐句声明与现有渲染器可见角色不同", beat,
                           expected=sorted(expected), visible=sorted(visible))

        if self.compiling:
            visible -= remote
        members = current_cast
        on_stage = visible
        if self.compiled and not single and ("addressee" in line or senders):
            members = self.frame_members(scene, beat, render_cast, auto_npc)
            on_stage = set() if by_cg or full_cover else renderer_visible(members, line, roles)
            allowed = line.get("privateCast", data.get("privateCast"))
            if allowed is not None:
                on_stage &= self.roles.members(allowed).keys()
        if leaked_phone := (visible & self.phone_remote) | (on_stage & senders):
            self.issue("ERR_PHONE_REMOTE_ACTOR_VISIBLE", scene,
                       "手机远端角色在当前房间可见" if marked_phone else "手机远端角色未入场却重新可见",
                       beat, actors=sorted(leaked_phone), visible=sorted(on_stage | leaked_phone),
                       phase="phone" if marked_phone else "after_phone")
        if revived := (visible & self.departed) - remote:
            self.issue("ERR_EXITED_ACTOR_VISIBLE", scene, "角色退场或隐藏后未重新入场却可见",
                       beat, actors=sorted(revived))

        private = line.get("privateCast", data.get("privateCast"))
        if private is None and (line.get("private") is True or data.get("private") is True):
            partner = line.get("addressee", data.get("addressee"))
            if not partner:
                raise ValueError("私密对话须提供 privateCast 或 addressee")
            private = [speaker] if partner == "self" or str(partner).startswith("phone:") else [speaker, partner]
        if private is not None:
            allowed = set(roles.members(private))
        elif cut is not None:
            allowed = cut
        elif (line.get("monologue") or line.get("voiceReverb")) and line.get("addressee") != "self":
            # Explicit composition can keep silent actors in an inner monologue.
            allowed = set(current_cast) if (scene_cast is not None and legacy is None and not self.compiled) or "activeCast" in line or "activeCast" in data else {speaker}
        else:
            allowed = None
        if self.compiling and private is not None:
            visible &= allowed
        if allowed is not None and (extra := visible - allowed):
            self.issue("ERR_PRIVATE_CAST_VISIBLE", scene, "独白或私密镜头带入无关立绘",
                       beat, actors=sorted(extra), allowed=sorted(allowed))
            if returned := extra & self.previous_departed - self.departed - self.phone_remote:
                self.issue("ERR_EXITED_ACTOR_VISIBLE", scene, "上一分场退出的无关角色仍在私密镜头可见",
                           beat, actors=sorted(returned))
        gaze = line.get("gazeTarget", data.get("gazeTarget"))
        if "addressee" in line:
            self.check_addressee(scene, beat, speaker, on_stage, members, gaze)
        if gaze and roles.require(gaze) not in visible and not by_cg and not full_cover:
            self.issue("ERR_GAZE_TARGET_NOT_VISIBLE", scene, "显式视线目标没有可见立绘", beat, target=gaze)

        kind = scene_kind
        if "background" in line or "backgroundName" in line:
            kind = self.background(scene, line.get("backgroundName", intent),
                                   (line.get("background") or "") if self.compiled or "background" in line else None, beat)
        if "afterBackground" in obj(line.get("prop")):
            self.background(scene, line.get("backgroundName", intent), line["prop"]["afterBackground"] or "", beat)
        if "afterBackground" in line:
            self.background(scene, line.get("backgroundName", intent), line["afterBackground"] or "", beat)
        if is_bedridden(line):
            self.standing_allowed = False
            self.bedridden = True
        elif (line.get("bedridden") is False or line.get("producerBedridden") is False
              or obj(line.get("posture")).get("producer") in ("standing", "recovered")):
            self.bedridden = False
        if standing_allowed(line) and not is_bedridden(line):
            self.standing_allowed = True
            self.bedridden = False
        if (kind == "hospital_room" and not self.standing_allowed) or self.bedridden:
            explicit_cg = by_cg and obj(cg).get("hideCast") is True
            # A CG without an explicit hideCast flag is not a posture declaration.
            standing = visible if not by_cg or explicit_cg else unmasked
            if self.compiling:
                visible.discard("producer")
            elif "producer" in standing and not full_cover:
                self.issue("ERR_BEDRIDDEN_STANDING_MODEL", scene, "卧床制作人的站立模型未隐藏或由显式 hideCast CG 接管",
                           beat, actors=["producer"])
        limit = frame_limit(data, line, self.max_visible,self.ceiling)
        # Producer silhouettes have their own slots outside the single-actor limit.
        counted = {r for r in visible if not crowd_silhouette(r, current_cast[r])} if single else visible
        if len(counted) > limit:
            self.issue("ERR_STAGE_OVERCROWDED", scene, f"同屏 {len(counted)} 人，超过上限 {limit}", beat,
                       visible=sorted(counted), limit=limit)
        self.departed.update(exits)

    def check_addressee(self, scene, beat, speaker, visible, members, gaze):
        line = beat.data
        partner = parse_addressee(line["addressee"], self.roles)
        audience = visible - {speaker}
        if partner == "self":
            if audience and not (line.get("monologue") or line.get("voiceReverb")):
                self.issue("ERR_MONOLOGUE_AUDIENCE_VISIBLE", scene, "独白镜头还有未压暗的听众", beat,
                           actors=sorted(audience))
        elif not partner.startswith("phone:") and partner not in visible:
            self.issue("ERR_ADDRESSEE_NOT_PRESENT", scene, "对话对象不在场", beat, addressee=partner)
        if speaker not in visible or not audience:
            return
        wrong = set()
        if gaze and (target := self.roles.require(gaze)) in audience and target != partner:
            wrong.add(target)
        # A caption-page eye override replaces the line direction on that page.
        pages = line.get("captionCues") or []
        overrides = {cue.get("cue"): cue.get("eye") for cue in line.get("actingCues") or []}
        eyes = {overrides.get(i) if overrides.get(i) not in (None, "auto") else line.get("eyeDirection")
                for i in range(max(1, len(pages)))} if pages else {line.get("eyeDirection")}
        if eyes & {"left", "right"}:
            # Use screen-space positions. Mirroring is compensated by micro-acting.js.
            # Only infer a person when the direction uniquely identifies them throughout the move.
            bounds = {}
            for actor in visible:
                member = members.get(actor, {})
                cue = dict(member)
                for role, update in [*cue_roles(member, self.roles), *cue_roles(line, self.roles)]:
                    if role is None or role == actor:
                        cue.update(update)
                start = alpha(cue.get("fromX", member.get("x", .5)), .5)
                end = alpha(cue.get("toX", start), start)
                bounds[actor] = (min(start, end), max(start, end))
            low, high = bounds[speaker]
            for eye in eyes & {"left", "right"}:
                possible = [r for r in audience if (bounds[r][0] < high if eye == "left" else bounds[r][1] > low)]
                if len(possible) == 1:
                    target = possible[0]
                    certain = bounds[target][1] < low if eye == "left" else bounds[target][0] > high
                    if certain and target != partner:
                        wrong.add(target)
        if wrong:
            self.issue("ERR_FACING_WRONG_TARGET", scene, "说话者朝向另一位在场角色", beat,
                       addressee=partner, targets=sorted(wrong))

    def run(self, scenes):
        for scene in scenes:
            try:
                self.validate_scene(scene)
            except (TypeError, ValueError) as error:
                self.issue("ERR_INVALID_STAGE_STATE", scene, str(error))
        return self.issues


def item_field_errors(item):
    """Shared type and policy checks for TOML and already compiled projects."""
    mode = item.get("mode")
    split = mode == "split"
    if mode not in ("focus", "split", "cinematic_cg"):
        yield "ITEM_CAST", "mode"
    if item.get("kind", "object") not in ("object", "text", "phone"):
        yield "ITEM_READ", "kind"
    if mode == "cinematic_cg":
        if not isinstance(item.get("cgCode"), str) or not item["cgCode"].strip():
            yield "ITEM_CONFLICT", "cgCode"
    elif not isinstance(item.get("url"), str) or not item["url"].startswith("/media/"):
        yield "ITEM_SOURCE", "url"
    for k in ("tilt", "mustKeepReaction", "showCaption", "hardCut", "hideCast"):
        if k in item and not isinstance(item[k], bool):
            yield "ITEM_MOTION", k
    for k in ("speaker", "dimColor", "caption"):
        if k in item and not isinstance(item[k], str):
            yield "ITEM_CAST" if k == "speaker" else "ITEM_READ", k
    if "soloCut" in item and not isinstance(item["soloCut"], (bool, str)):
        yield "ITEM_CAST", "soloCut"
    for k, lo, hi, code in (
        ("start", 0, math.inf, "ITEM_SPAN"), ("offset", 0, math.inf, "ITEM_SPAN"),
        ("duration", 0, math.inf, "ITEM_SPAN"), ("castX", .28, .32, "ITEM_CAST"),
        ("cx", 0, 1920, "ITEM_SAFE"), ("bgBlurPx", 0, math.inf, "ITEM_SAFE"),
        ("maxW", 820 if split else 1120, 920 if split else 1420, "ITEM_SAFE"),
        ("heightFrac", .68 if split else .74, .76 if split else .82, "ITEM_SAFE"),
        ("readChars", 0, math.inf, "ITEM_READ"), ("textPx", 0, math.inf, "ITEM_READ"),
        ("smallTextPx", 0, math.inf, "ITEM_READ"),
    ):
        if k in item:
            v = item[k]
            if type(v) not in (float, int) or not math.isfinite(v) or not lo <= v <= hi or (k == "duration" and not v):
                yield code, k
    if mode == "focus" and (item.get("hideCast", True) is not True or item.get("mustKeepReaction")):
        yield "ITEM_CAST", "hideCast"
    if split and item.get("hideCast"):
        yield "ITEM_CAST", "hideCast"
    if mode != "focus" and item.get("position") == "center":
        yield "ITEM_OVERLAP", "position"
    if item.get("kind") in ("text", "phone") and (item.get("tilt") or item.get("fx") or item.get("shake")):
        yield "ITEM_MOTION", "tilt/fx"


def _inspect_items(project, jobs):
    """Keep the renderer authoritative for shot selection, ENZA wraps and geometry."""
    import subprocess
    from PIL import ImageFont

    # Only send layout inputs. No audio, production metadata or executable input.
    def select(data, keys):
        return {k: data[k] for k in keys.split() if k in data}

    data = select(project, "stage dialogueStyle showDialogue film_kit")
    data["scenes"] = []
    needed = {job["sceneIndex"] for job in jobs}
    glyphs = set()
    for i, scene in enumerate(project["scenes"]):
        if i not in needed:
            data["scenes"].append({"lines": []})
            continue
        s = select(scene, "cast privateCast hideCast hideSpeakerBadge crowdMode npcMode")
        s["lines"] = []
        for line in scene["lines"]:
            row = select(line, "id speaker activeCast privateCast hideCast shot actorCues hideSpeaker "
                               "speakerNameZh hideDialogue text translation captionCues duration audioDuration postGap")
            glyphs.update((row.get("translation") or "") + (row.get("text") or ""))
            s["lines"].append(row)
        data["scenes"].append(s)
    # The browser measures complete strings. Preflight uses font advances at
    # design size, conservatively counting one em if this font isn't installed.
    try:
        font = ImageFont.truetype("msyhbd.ttc", 2048)
        widths = {c: font.getlength(c)/2048 for c in glyphs if ord(c) < 0x3000}
    except OSError:
        widths = {}
    program = """
import {readFileSync} from 'node:fs';
import {inspectItem} from './web/stage.js';
const {project,jobs,widths,silhouettes}=JSON.parse(readFileSync(0,'utf8'));
const ctx={save(){},restore(){},measureText(s){
  const em=Number(this.font.match(/([0-9.]+)px/)[1]);
  return {width:[...s].reduce((w,c)=>w+(widths[c]??1)*em,0)};
}};
process.stdout.write(JSON.stringify(jobs.map(job=>inspectItem(project,job,ctx,{silhouettes}))));
"""
    payload = dict(project=data, jobs=jobs, widths=widths,
                   silhouettes=dict.fromkeys(read_json(STUDIO/"library/silhouettes.json", default={}), True))
    result = subprocess.run(["node", "--input-type=module", "-e", program], cwd=STUDIO,
                            input=json.dumps(payload, allow_nan=False), text=True, encoding="utf8",
                            capture_output=True, timeout=30)
    if result.returncode:
        raise ValueError("道具布局检查失败 " + result.stderr[:500])
    return json.loads(result.stdout)


def _item_image(url, digest=None):
    from PIL import Image
    from core import asset_path
    if not isinstance(url, str) or not url.startswith("/media/"):
        raise ValueError("非法素材路径")
    path = asset_path(url)
    with Image.open(path) as image:
        width, height = image.size
        image.verify()
    if width <= 0 or height <= 0 or (digest and hashlib.sha256(path.read_bytes()).hexdigest() != digest):
        raise ValueError("图片为空或已被替换")
    return dict(width=width, height=height)


def validate_item_events(project, timeline_data=None):
    """Legacy popups are advisory. Only opted-in v2 layouts can block export."""
    from core import timeline
    issues, jobs, groups = [], [], set()
    scenes = project.get("scenes", [])
    def opted_in(scene, popup):
        return (scene.get("itemEvents") or obj(project.get("stage")).get("itemLayoutVersion") == 2
                or obj(popup).get("mode"))

    v2 = False
    for scene in scenes:
        if "itemEvents" in scene:
            v2 = True
        for line in scene.get("lines", []):
            if line.get("itemPopup"):
                if opted_in(scene, line["itemPopup"]):
                    v2 = True
                else:
                    issues.append(dict(code="ITEM_OVERLAP", severity="warning", scene_id=scene["id"],
                                       line_id=line["id"], message="旧版道具可能遮挡角色或 CG，建议升级到 v2 focus / split"))
    if not v2:
        return issues
    entries = timeline_data if timeline_data is not None else timeline(project)
    if isinstance(entries, tuple):
        entries = entries[0]
    if isinstance(entries, dict):
        entries = entries["items"]
    by_id = {e["data"]["id"]: e for e in entries}
    # Derive UI windows from the supplied clock, including a toast carried
    # from the preceding line. Scene tags start after the transition.
    from core import scene_times
    timings = {s["scene"]: s for s in scene_times(project)}
    toasts = [e["start"] + obj(e["data"]["bgmToast"]).get("offset", 0)
              for e in entries if e["data"].get("bgmToast")]
    toasts.extend(timings[i]["start"] + obj(s["bgmToast"]).get("offset", 0)
                  for i, s in enumerate(scenes) if s.get("bgmToast") and i in timings)

    def report(code, message, severity="error"):
        issues.append(dict(code=code, message=message, severity=severity, scene_id=scene["id"], line_id=lid))

    for si, scene in enumerate(scenes):
        lines = scene["lines"]
        events = scene.get("itemEvents", [])
        lid = lines[0]["id"] if lines else None
        if not isinstance(events, list):
            report("ITEM_SPAN", "itemEvents 须为数组")
            continue
        pending = []
        for item in events:
            if not isinstance(item, dict):
                report("ITEM_SPAN", "itemEvents 元素须为对象")
                continue
            pending.append((item, item.get("firstId", item.get("fromLine")), item.get("lastId", item.get("toLine"))))
        for line in lines:
            popup = line.get("itemPopup")
            if popup and opted_in(scene, popup):
                pending.append((obj(popup), line["id"], line["id"]))

        intervals = []
        for spec, lid, last_id in pending:
            if not isinstance(lid, str) or not isinstance(last_id, str):
                lid = None
                report("ITEM_SPAN", "缺少起止行")
                continue
            a, b = by_id.get(lid), by_id.get(last_id)
            group = spec.get("groupId", spec.get("id", lid))
            if not a or not b or a["scene"] != si or b["scene"] != si or a["line"] > b["line"]:
                report("ITEM_SPAN", f"无效或跨场的锚点 {lid}..{last_id}")
                continue
            if not isinstance(group, str) or not group.strip() or group in groups:
                report("ITEM_SPAN", f"道具组缺失或重复 {group}")
                continue
            groups.add(group)
            errors = list(item_field_errors(spec))
            for code, field in errors:
                report(code, f"{group} 道具配置错误 {field}")
            if errors:
                continue
            start = a["start"] + spec.get("offset", spec.get("start", 0))
            duration = spec.get("duration", b["end"]-start)
            end = start + duration
            if duration <= 0 or start >= a["end"] or end > b["end"]+1e-6 or end <= b["start"]:
                report("ITEM_SPAN", f"{group} 时间越界或未覆盖末行")
                continue
            if any(start < y-1e-6 and end > x+1e-6 for x, y in intervals):
                report("ITEM_CONFLICT", f"{group} 与另一道具同时展示")
            intervals.append((start, end))
            mode = spec["mode"]
            cinematic = mode == "cinematic_cg"
            url = spec.get("url")
            for line in lines[a["line"]:b["line"]+1]:
                cg = line.get("cg", scene.get("cg"))
                if cinematic:
                    if not url:
                        url = obj(cg).get("url")
                    if not cg or obj(cg).get("code") != spec["cgCode"] or obj(cg).get("url") != url or obj(cg).get("hideCast") is not True:
                        report("ITEM_CONFLICT", f"{line['id']} 缺少同组 hideCast CG")
                elif cg:
                    report("ITEM_CONFLICT", f"{line['id']} 已有 CG")
                if any(line.get(k, scene.get(k)) for k in ("phone", "phoneChat", "coverCard", "noticeCard",
                                                           "disclaimerCard", "narrationCard", "card", "prop")):
                    report("ITEM_CONFLICT", f"{line['id']} 已有手机或剧情卡")
                if line.get("chapterCard") and start < by_id[line["id"]]["start"] + obj(line["chapterCard"]).get("duration", 2.4):
                    report("ITEM_CONFLICT", f"{line['id']} 章节卡尚未退场")
            timing = timings[si]
            if scene.get("chapterCard") and start < timing["start"] + obj(scene["chapterCard"]).get("duration", 2.4):
                report("ITEM_CONFLICT", "场景章节卡尚未退场")
            tag = scene.get("placeTag")
            if isinstance(tag, str):
                tag = {"text": tag}
            tag_start = timing["start"] + timing["transitionDuration"] + obj(tag).get("delay", .35)
            if end <= tag_start or start >= tag_start + obj(tag).get("hold", 4.2) + .5:
                tag = None
            if spec.get("kind") in ("text", "phone") and not cinematic:
                stable = duration - (0 if spec.get("hardCut") else .42 if mode == "split" else .44)
                if stable+1e-6 < max(2.5, spec.get("readChars", 0)/8):
                    report("ITEM_READ", f"{group} 稳定阅读时间不足")
            try:
                size = _item_image(url, spec.get("sha256"))
            except (ValueError, OSError, SyntaxError) as exc:
                report("ITEM_SOURCE", f"{group} 素材损坏或缺失 {exc}")
                continue
            jobs.append(dict(sceneIndex=si, first=a["line"], last=b["line"], spec=spec, imageSize=size,
                             start=start, end=end, tag=tag, toast=any(t < end and t+4 > start for t in toasts)))

    if not jobs:
        return issues
    for job, result in zip(jobs, _inspect_items(project, jobs), strict=True):
        scene = scenes[job["sceneIndex"]]
        first, last, spec = job["first"], job["last"], job["spec"]
        lid = scene["lines"][first]["id"]
        if result.get("unsafe"):
            report("ITEM_SAFE", "道具越出画面、侵入 ENZA 安全带或与时钟、曲名提示相交")
        if result.get("overlap") or (spec["mode"] == "split" and spec.get("cx", 1320) < result.get("cx", 0)-1e-6):
            report("ITEM_OVERLAP", "分栏道具侵入左侧角色区")
        if spec["mode"] == "split" and spec.get("cx", 1320) > result.get("cx", 1920)+1e-6:
            report("ITEM_SAFE", "分栏道具入场越出画面")
        for k, minimum in (("textPx", 28), ("smallTextPx", 24)):
            if k in spec and spec[k]*result.get("scale", 1) < minimum:
                report("ITEM_READ", f"{k} 缩放后字高不足 {minimum}px")
        for index, cast in enumerate(result.get("casts", []), first):
            line = scene["lines"][index]
            lid = line["id"]
            speaker = line.get("speaker")
            if spec["mode"] == "split":
                solo = spec.get("soloCut")
                lead = spec.get("speaker") or (solo if isinstance(solo, str) else speaker)
                if (len(cast) != 1 and not (solo or spec.get("speaker"))) or lead not in cast or (
                        speaker and speaker != "narrator" and lead != speaker and not line.get("offscreen")):
                    report("ITEM_CAST", "split 须为单人镜头，或显式选定在场主讲人")
            elif spec["mode"] == "focus":
                # Only the covered interval is an insert. The underlying shot
                # must still contain its speaker before and after the event.
                entry = by_id[lid]
                start, end = job["start"], job["end"]
                if (start > entry["start"]+1e-6 or end < entry["end"]-1e-6) and (
                        speaker and speaker != "narrator" and speaker not in cast and not line.get("offscreen")):
                    report("ITEM_CAST", "focus 区间外说话人未在画内")
    return issues


def project_issues(project, *, background_map=None, max_visible=None, backgrounds=None,
                   roles=None, reference=None, include_warnings=False):
    from core import CONFIG, contained
    if max_visible is None:
        max_visible=project.get('stage',{}).get('maxActors',6) if project.get('stylePreset')=='narcissuu' and project.get('format')=='story' else 4

    script = CONFIG.get("legacy_projects", {}).get("stageReferences", {}).get(project.get("id"))
    if reference is None and script:
        roles = roles or Roles()
        source = contained(STUDIO / "inputs", script)
        if not source.is_file():
            raise ValueError("参考台本缺失：" + script)
        reference = {scene.id: scene for scene in parse_script(source.read_text(encoding="utf-8-sig"), roles)}
    resolver = backgrounds or Backgrounds(STUDIO / "library/backgrounds.json", STUDIO,
                                          {**project.get("backgroundMap", {}), **(background_map or {})},
                                          project.get("id"))
    issues = Validator(roles or Roles(), resolver, compiled=True, max_visible=max_visible,
                       project=project, reference=reference).run(parse_project(project))
    # stage_gate.enforce treats every returned record as a blocker.
    issues.extend(i for i in validate_item_events(project)
                  if include_warnings or i.get("severity") != "warning")
    return issues


def require_clean(issues):
    issues = [i for i in issues if i.get("severity") != "warning"]
    if issues:
        raise ValueError("\n".join(
            f"{i.get('source_line', '?')} {i['scene_id']} {i.get('line_id', '')} {i['code']} {i['message']}"
            for i in issues))


def audit(path, roles, args, reference):
    result = {"path": str(path), "format": path.suffix.lower().lstrip("."), "issues": []}
    try:
        raw = path.read_bytes()
        result["sha256"] = hashlib.sha256(raw).hexdigest()
        text = raw.decode("utf-8-sig")
        if result["format"] == "md":
            project = {}
            scenes = parse_script(text, roles)
        elif result["format"] == "json":
            project = json.loads(text)
            scenes = parse_project(project)
        else:
            raise InputError("输入须为 .md 或 .json")
        mapping = project.get("backgroundMap", {})
        if not isinstance(mapping, dict):
            raise InputError("backgroundMap 必须为对象")
        if args.background_map:
            override = read_json(args.background_map)
            if not isinstance(override, dict):
                raise InputError("--background-map 必须指向 JSON 对象")
            mapping = {**mapping, **override}
        project_id = args.project_id or project.get("id")
        if not project_id:
            shared = args.asset_root / "library/shared"
            project_id = next((candidate for candidate in (path.parent.name, path.stem)
                               if (shared / candidate).is_dir()), None)
        backgrounds = Backgrounds(args.backgrounds, args.asset_root, mapping, project_id)
        validator = Validator(roles, backgrounds, compiled=result["format"] == "json",
                              max_visible=args.max_visible, project=project, reference=reference)
        result.update(scene_count=len(scenes), line_count=sum(len(scene.beats) for scene in scenes),
                      issues=validator.run(scenes) + validate_item_events(project))
    except (OSError, ValueError, TypeError, KeyError) as error:
        issue = {"code": "ERR_INVALID_INPUT", "message": str(error)}
        if getattr(error, "source_line", None) is not None:
            issue["source_line"] = error.source_line
        result["issues"].append(issue)
    result["counts"] = {code: sum(i["code"] == code for i in result["issues"])
                        for code in sorted({i["code"] for i in result["issues"]})}
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+", type=Path, help="双语 .md 或编译后工程 .json")
    parser.add_argument("--backgrounds", type=Path, default=STUDIO / "library/backgrounds.json")
    parser.add_argument("--asset-root", type=Path, default=STUDIO, help="/media/ 资产根目录")
    parser.add_argument("--project-id", help="台本对应的 shared/<id> 素材目录")
    parser.add_argument("--background-map", type=Path, help="背景名到本机图片的显式 JSON 映射")
    parser.add_argument("--reference-script", type=Path, help="为编译工程补充分场及逐句的台本来源")
    parser.add_argument("--max-visible", type=int, choices=range(1, 5), default=4)
    parser.add_argument("--json", "--out", dest="output", type=Path, help="审计 JSON 输出文件")
    args = parser.parse_args(argv)
    protected = [*args.inputs, args.backgrounds, args.background_map, args.reference_script]
    if args.output and any(args.output.resolve() == path.resolve() for path in protected if path):
        parser.error("报告路径不可覆盖输入")
    roles = Roles()
    reference = {}
    if args.reference_script:
        try:
            reference = {scene.id: scene for scene in parse_script(
                args.reference_script.read_text(encoding="utf-8-sig"), roles)}
        except (OSError, ValueError) as error:
            where = getattr(error, "source_line", None)
            parser.error(f"{args.reference_script}{f':{where}' if where else ''}: {error}")
    results = [audit(path, roles, args, reference) for path in args.inputs]
    def failed(result):
        return any(i.get("severity") != "warning" for i in result["issues"])
    status = int(any(failed(result) for result in results))
    report = {"exit_code": status, "reference_script": str(args.reference_script) if args.reference_script else None,
              "results": results}
    if args.output:
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for result in results:
        for issue in result["issues"]:
            where = ":".join(str(issue[key]) for key in ("source_line", "scene_id", "line_id") if key in issue)
            print(f"{result['path']}{':' + where if where else ''} {issue['code']} {issue['message']}")
        print(f"{result['path']} {'FAIL' if failed(result) else 'PASS'} {len(result['issues'])} 项")
    return status


if __name__ == "__main__":
    sys.exit(main())
