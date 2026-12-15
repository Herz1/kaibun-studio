"""角色演出预设库的读取与骨架动画校验。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import core
import review

PRESETS_DIR = core.LIBRARY / "acting-presets"
EMOTIONS = ("calm", "happy", "shy", "sad", "angry", "thinking", "surprised")
CHARACTER_ALIASES = {"luka": "luca"}
REQUIRED_ITEM_KEYS = ("id", "body", "face", "poseGroup", "note")


def resolve_character_id(character: str) -> str:
    raw = str(character or "").strip()
    return CHARACTER_ALIASES.get(raw, raw)


def preset_path(character: str, presets_dir: Path | None = None) -> Path:
    base = Path(presets_dir) if presets_dir is not None else PRESETS_DIR
    cid = resolve_character_id(character)
    core.safe_id(cid)
    return base / f"{cid}.json"


def load_preset(character: str, presets_dir: Path | None = None) -> dict | None:
    if not character:
        return None
    try:
        path = preset_path(character, presets_dir)
    except ValueError:
        return None
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8-sig"))


def load_all(presets_dir: Path | None = None) -> dict[str, dict]:
    base = Path(presets_dir) if presets_dir is not None else PRESETS_DIR
    if not base.is_dir():
        return {}
    result = {}
    for path in sorted(base.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        cid = resolve_character_id(data.get("character") or path.stem)
        result[cid] = data
    return result


def _outfit_animations(character: str, outfit: str, outfits_list=None) -> dict:
    pool = outfits_list if outfits_list is not None else core.outfits()
    info = review.actor_animations(
        {"cast": [{"character": character, "outfit": outfit}]},
        character,
        pool,
    )
    return info


def validate_preset(
    data: dict,
    animations: dict | set[str] | None = None,
    *,
    outfits_list=None,
    min_per_emotion: int = 2,
    max_per_emotion: int = 4,
) -> list[str]:
    """校验单份角色演出预设；返回错误列表（为空表示通过）。"""
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["预设顶层必须是 JSON 对象"]

    character = data.get("character")
    outfit = data.get("outfit")
    presets = data.get("presets")

    if not isinstance(character, str) or not character.strip():
        errors.append("缺少有效的 character 字段")
    if not isinstance(outfit, str) or not outfit.strip():
        errors.append("缺少有效的 outfit 字段")
    if not isinstance(presets, dict):
        errors.append("缺少有效的 presets 对象")
        return errors

    body_set: set[str] = set()
    face_set: set[str] = set()
    all_set: set[str] = set()
    if animations is not None:
        if isinstance(animations, dict):
            body_set = set(animations.get("body", []))
            face_set = set(animations.get("face", []))
            all_set = set(animations.get("all", [])) | body_set | face_set
        else:
            all_set = set(animations)
    elif isinstance(character, str) and isinstance(outfit, str) and character.strip() and outfit.strip():
        info = _outfit_animations(character, outfit, outfits_list)
        body_set = set(info.get("body", []))
        face_set = set(info.get("face", []))
        all_set = set(info.get("all", []))
        if not all_set:
            errors.append(f"衣装 {outfit} 找不到可用骨架动画列表")

    extra_emotions = [k for k in presets.keys() if k not in EMOTIONS]
    if extra_emotions:
        errors.append(f"存在未知情绪键：{', '.join(extra_emotions)}")

    seen_ids: set[str] = set()
    for emotion in EMOTIONS:
        items = presets.get(emotion)
        if not isinstance(items, list):
            errors.append(f"缺少情绪 {emotion} 的候选列表")
            continue
        if not (min_per_emotion <= len(items) <= max_per_emotion):
            errors.append(
                f"情绪 {emotion} 候选数量为 {len(items)}，需在 {min_per_emotion}–{max_per_emotion} 之间"
            )
        for idx, item in enumerate(items):
            loc = f"{emotion}[{idx}]"
            if not isinstance(item, dict):
                errors.append(f"{loc} 必须是对象")
                continue
            for key in REQUIRED_ITEM_KEYS:
                val = item.get(key)
                if not isinstance(val, str) or not val.strip():
                    errors.append(f"{loc} 缺少非空字符串字段 {key}")
            pid = item.get("id")
            if isinstance(pid, str) and pid:
                if pid in seen_ids:
                    errors.append(f"预设 id 重复：{pid}")
                seen_ids.add(pid)
            body = item.get("body")
            face = item.get("face")
            if isinstance(body, str) and body:
                if body_set and body not in body_set:
                    errors.append(f"{loc} ({pid}) 的 body 动画不存在于衣装 {outfit}：{body}")
                elif not body_set and all_set and body not in all_set:
                    errors.append(f"{loc} ({pid}) 的 body 动画不存在于衣装 {outfit}：{body}")
            if isinstance(face, str) and face:
                if face_set and face not in face_set:
                    errors.append(f"{loc} ({pid}) 的 face 动画不存在于衣装 {outfit}：{face}")
                elif not face_set and all_set and face not in all_set:
                    errors.append(f"{loc} ({pid}) 的 face 动画不存在于衣装 {outfit}：{face}")

    return errors


def validate_all(presets_dir: Path | None = None) -> tuple[bool, dict]:
    base = Path(presets_dir) if presets_dir is not None else PRESETS_DIR
    if not base.is_dir():
        return False, {"error": f"目录不存在：{base}", "files": {}}
    paths = sorted(base.glob("*.json"))
    if not paths:
        return False, {"error": f"目录下没有预设 JSON：{base}", "files": {}}
    outfits_list = core.outfits()
    results = {}
    ok = True
    for path in paths:
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            ok = False
            results[path.name] = {"ok": False, "errors": [f"JSON 解析失败：{exc}"]}
            continue
        errors = validate_preset(data, outfits_list=outfits_list)
        if data.get("character") != path.stem:
            errors.append(f"文件名 {path.stem} 与 character 字段 {data.get('character')} 不一致")
        count = sum(len(v) for v in (data.get("presets") or {}).values() if isinstance(v, list))
        file_ok = not errors
        if not file_ok:
            ok = False
        results[path.name] = {
            "ok": file_ok,
            "character": data.get("character"),
            "outfit": data.get("outfit"),
            "count": count,
            "errors": errors,
        }
    return ok, {"dir": str(base), "files": results}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="角色演出预设库校验工具")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_val = sub.add_parser("validate", help="校验所有角色预设文件的格式与骨架动画名")
    p_val.add_argument("--dir", type=Path, default=None, help="指定预设目录（默认 library/acting-presets）")
    args = parser.parse_args(argv)

    if args.cmd == "validate":
        ok, report = validate_all(args.dir)
        if "error" in report:
            print(f"[FAIL] {report['error']}", file=sys.stderr)
            return 1
        total_presets = 0
        for name, info in report["files"].items():
            status = "OK" if info["ok"] else "FAIL"
            total_presets += info.get("count", 0)
            print(f"[{status}] {name} ({info.get('character')} @ {info.get('outfit')}): {info.get('count', 0)} presets")
            for err in info.get("errors", []):
                print(f"  - {err}", file=sys.stderr)
        print(f"Summary: {len(report['files'])} files, {total_presets} presets, status={'PASS' if ok else 'FAIL'}")
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
