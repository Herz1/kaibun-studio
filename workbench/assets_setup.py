"""本地工作台素材对接与初始化工具。

仅在本机操作被 .gitignore 忽略的 library/、work/vendor/eventviewer/、
config.local.json 与 voices.local.json，不向公开仓库写入任何素材文件或凭据。

常用命令（在 workbench/ 目录下运行）：
  python -B gws.py assets status
  python -B gws.py assets link --from <已有素材目录> [--eidolon <外部运行库目录>]
  python -B gws.py assets unlink
  python -B gws.py assets init [--with-templates]
  python -B gws.py assets fetch --all-basic [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent

LIBRARY_DIRS = (
    "backgrounds",
    "spine",
    "thumbnails",
    "sounds",
    "voices",
    "silhouettes",
    "acting-presets",
    "shared/inbox",
    "shared/starter",
    "game-bg",
    "canon",
)

LIBRARY_MARKERS = (
    "backgrounds.json",
    "sounds.json",
    "outfits.json",
    "silhouettes.json",
    "backgrounds",
    "spine",
    "sounds",
    "voices",
)

VOICE_ID_RE = re.compile(r"^[a-fA-F0-9]{32}$")


def _read_json(path: Path, default):
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text("utf-8-sig"))
    except (OSError, ValueError):
        return default


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _load_config(root: Path = ROOT) -> dict:
    cfg = _read_json(root / "config.json", {})
    if not isinstance(cfg, dict):
        cfg = {}
    local = _read_json(root / "config.local.json", {})
    if isinstance(local, dict):
        cfg = {**cfg, **local}
    return cfg


def is_link_or_junction(path: Path) -> bool:
    """判断路径是否为符号链接或 Windows NTFS 目录联接（Junction）。"""
    if path.is_symlink():
        return True
    if os.name == "nt":
        isjunction = getattr(os.path, "isjunction", None)
        if callable(isjunction):
            try:
                if isjunction(path):
                    return True
            except OSError:
                pass
        try:
            st = os.lstat(path)
            attrs = getattr(st, "st_file_attributes", 0)
            reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
            if bool(attrs & reparse):
                return True
        except OSError:
            return False
    return False


def _exists_or_link(path: Path) -> bool:
    return path.exists() or is_link_or_junction(path)


def link_target(path: Path) -> Path | None:
    """返回软链或目录联接指向的真实目标目录；非链接返回 None。"""
    if not is_link_or_junction(path):
        return None
    try:
        return Path(os.path.realpath(path))
    except OSError:
        return None


def _is_dir_empty(path: Path) -> bool:
    try:
        return next(path.iterdir(), None) is None
    except OSError:
        return False


def create_dir_link(link_path: Path, target_dir: Path, *, force: bool = False, dry_run: bool = False) -> dict:
    """将 link_path 建立为指向 target_dir 的目录联接（Windows Junction / POSIX Symlink）。

    安全规则：
    - 若目标已是真实且非空的普通目录，拒绝覆盖，防止误删用户本地素材；
    - 若目标是空目录（如初次启动自动生成的空 library/），先安全移除空目录再建立联接；
    - 若目标已是联接/软链，默认仅当指向同一源时复用，指向不同源需传入 force=True。
    """
    target_resolved = target_dir.resolve()
    if not target_resolved.is_dir():
        raise FileNotFoundError(f"源素材目录不存在或不是目录：{target_dir}")
    link_abs = Path(os.path.abspath(link_path))
    if not is_link_or_junction(link_path) and (
        link_path.parent.resolve() == target_resolved
        or link_abs == target_resolved
        or link_path.resolve(strict=False) == target_resolved
    ):
        raise ValueError(f"目标链接与源目录不能相同：{link_path}")

    action = "link"
    if _exists_or_link(link_path):
        if is_link_or_junction(link_path):
            current = link_target(link_path)
            if current and current.resolve() == target_resolved:
                return {"path": str(link_path), "target": str(target_resolved), "action": "unchanged"}
            if not force:
                raise FileExistsError(
                    f"目标已是软链/目录联接（当前指向 {current}）。如需切换请加上 --force：{link_path}"
                )
            action = "relink"
        elif link_path.is_dir():
            if not _is_dir_empty(link_path):
                raise FileExistsError(
                    f"目标目录非空，为保护本地素材已停止操作：{link_path}（请先移走或备份后再重试）"
                )
            action = "replace-empty-dir"
        else:
            raise FileExistsError(f"目标路径已存在且不是目录：{link_path}")

    if dry_run:
        return {"path": str(link_path), "target": str(target_resolved), "action": f"dry-run:{action}"}

    link_path.parent.mkdir(parents=True, exist_ok=True)
    if action == "relink":
        remove_dir_link(link_path)
    elif action == "replace-empty-dir":
        link_path.rmdir()

    if os.name == "nt":
        # Windows 上目录联接（mklink /J）无需管理员权限，且能让 core.contained() 的 resolve() 一致通过。
        result = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link_path), str(target_resolved)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()
            raise RuntimeError(f"创建 Windows 目录联接失败：{detail}")
    else:
        os.symlink(str(target_resolved), str(link_path), target_is_directory=True)

    return {"path": str(link_path), "target": str(target_resolved), "action": action}


def remove_dir_link(link_path: Path, *, dry_run: bool = False) -> dict:
    """安全移除目录联接或软链本身，绝不删除源目录中的任何文件。"""
    if not _exists_or_link(link_path):
        return {"path": str(link_path), "action": "missing"}
    if not is_link_or_junction(link_path):
        raise ValueError(f"路径不是软链/目录联接，为防误删真实素材已拒绝移除：{link_path}")
    target = link_target(link_path)
    if dry_run:
        return {"path": str(link_path), "target": str(target or ""), "action": "dry-run:unlink"}
    if os.name == "nt" and not link_path.is_symlink():
        # NTFS Junction 用 os.rmdir 仅解除联接点本身，不会触碰源目录内容。
        os.rmdir(link_path)
    else:
        os.unlink(link_path)
    return {"path": str(link_path), "target": str(target or ""), "action": "unlinked"}


def _looks_like_library(path: Path) -> bool:
    return path.is_dir() and any((path / marker).exists() for marker in LIBRARY_MARKERS)


def resolve_source_paths(source: Path) -> dict[str, Path | None]:
    """智能识别传入的已有工程根目录、studio 目录或直接的 library 目录。"""
    candidate = Path(source).expanduser().resolve()
    if not candidate.is_dir():
        raise FileNotFoundError(f"指定的源路径不存在或不是目录：{source}")

    library_src: Path | None = None
    studio_dir: Path | None = None

    if candidate.name.lower() == "library" or _looks_like_library(candidate):
        library_src = candidate
        studio_dir = candidate.parent
    elif (candidate / "library").is_dir():
        library_src = candidate / "library"
        studio_dir = candidate
    elif (candidate / "studio" / "library").is_dir():
        library_src = candidate / "studio" / "library"
        studio_dir = candidate / "studio"
    else:
        raise FileNotFoundError(
            f"在 {candidate} 下未找到 library/（支持传入原项目根目录、studio/ 或直接传入 library/）"
        )

    eventviewer_src = None
    if studio_dir is not None:
        ev = studio_dir / "work" / "vendor" / "eventviewer"
        if (ev / "main.html").is_file():
            eventviewer_src = ev

    return {"library": library_src, "studio": studio_dir, "eventviewer": eventviewer_src}


def _count_files(path: Path, suffixes: set[str] | None = None) -> int:
    if not path.is_dir():
        return 0
    total = 0
    for item in path.rglob("*"):
        if item.is_file() and (suffixes is None or item.suffix.lower() in suffixes):
            total += 1
    return total


def _count_ready_spine(spine_dir: Path) -> int:
    if not spine_dir.is_dir():
        return 0
    count = 0
    for atlas in spine_dir.rglob("data.atlas"):
        if (atlas.parent / "data.json").is_file():
            count += 1
    return count


def inspect_assets(root: Path = ROOT) -> dict:
    """全面体检当前本地工作台的素材库、Spine Runtime、音色映射与渲染依赖状态。"""
    cfg = _load_config(root)
    library = root / "library"
    eidolon_raw = str(cfg.get("eidolon_root") or "").strip()
    eidolon = Path(eidolon_raw).expanduser().resolve() if eidolon_raw else None
    eventviewer = root / "work" / "vendor" / "eventviewer"

    bg_list = _read_json(library / "backgrounds.json", [])
    sound_list = _read_json(library / "sounds.json", [])
    cand_list = _read_json(library / "sound_candidates.json", [])
    outfit_list = _read_json(library / "outfits.json", [])
    sil_map = _read_json(library / "silhouettes.json", {})
    voices_local = _read_json(root / "voices.local.json", {})

    bgm_count = sum(1 for x in sound_list if isinstance(x, dict) and x.get("kind") == "bgm")
    se_count = sum(1 for x in sound_list if isinstance(x, dict) and x.get("kind") == "se")
    voice_chars = 0
    voice_wavs = 0
    if (library / "voices").is_dir():
        for child in (library / "voices").iterdir():
            if child.is_dir():
                wavs = list(child.glob("*.wav"))
                if wavs:
                    voice_chars += 1
                    voice_wavs += len(wavs)

    mapped_fish_voices = (
        sum(1 for v in voices_local.values() if isinstance(v, str) and VOICE_ID_RE.match(v))
        if isinstance(voices_local, dict)
        else 0
    )

    spine_runtime_ok = bool(eidolon and (eidolon / "frontend/public/vendor/spine-3.6/spine-webgl.js").is_file())
    eidolon_roster_ok = bool(eidolon and (eidolon / "characters/characters.toml").is_file())
    eidolon_spine_ok = bool(eidolon and (eidolon / "corpus/stand/source/spine_manifest.json").is_file())

    playwright_raw = str(cfg.get("playwright_module") or "").strip()
    playwright_ok = bool(playwright_raw and Path(playwright_raw).is_file())
    ffmpeg_raw = str(cfg.get("export_ffmpeg") or "").strip()
    ffmpeg_path = ffmpeg_raw if (ffmpeg_raw and Path(ffmpeg_raw).is_file()) else (shutil.which("ffmpeg") or "")

    lib_state = "linked" if is_link_or_junction(library) else ("directory" if library.is_dir() else "missing")
    ev_state = "linked" if is_link_or_junction(eventviewer) else ("directory" if eventviewer.is_dir() else "missing")

    report = {
        "workbenchRoot": str(root),
        "library": {
            "path": str(library),
            "mode": lib_state,
            "target": str(link_target(library) or ""),
            "backgroundsIndexed": len(bg_list) if isinstance(bg_list, list) else 0,
            "backgroundFiles": _count_files(library / "backgrounds", {".jpg", ".jpeg", ".png", ".webp"}),
            "outfitsIndexed": len(outfit_list) if isinstance(outfit_list, list) else 0,
            "spineLocalReady": _count_ready_spine(library / "spine"),
            "thumbnails": _count_files(library / "thumbnails", {".png", ".jpg", ".jpeg", ".webp"}),
            "bgmIndexed": bgm_count,
            "seIndexed": se_count,
            "soundFiles": _count_files(library / "sounds", {".mp3", ".m4a", ".wav", ".ogg", ".flac", ".opus", ".aac"}),
            "soundCandidates": len(cand_list) if isinstance(cand_list, list) else 0,
            "voiceReferenceChars": voice_chars,
            "voiceReferenceFiles": voice_wavs,
            "silhouettes": len(sil_map) if isinstance(sil_map, dict) else 0,
            "actingPresets": _count_files(library / "acting-presets", {".json"}),
            "sharedFiles": _count_files(library / "shared", {".png", ".jpg", ".jpeg", ".webp"}),
            "gameBgFiles": _count_files(library / "game-bg"),
            "canonFiles": _count_files(library / "canon"),
            "irodoriLoraFiles": _count_files(library / "irodori-lora"),
        },
        "eidolon": {
            "configured": bool(eidolon_raw),
            "path": str(eidolon) if eidolon else "",
            "spineRuntimeReady": spine_runtime_ok,
            "charactersRosterReady": eidolon_roster_ok,
            "sourceSpineReady": eidolon_spine_ok,
        },
        "eventviewer": {
            "path": str(eventviewer),
            "mode": ev_state,
            "target": str(link_target(eventviewer) or ""),
            "ready": (eventviewer / "main.html").is_file(),
        },
        "localConfig": {
            "configLocalExists": (root / "config.local.json").is_file(),
            "voicesLocalExists": (root / "voices.local.json").is_file(),
            "mappedFishVoices": mapped_fish_voices,
            "playwrightReady": playwright_ok,
            "ffmpegReady": bool(ffmpeg_path),
            "ffmpegPath": ffmpeg_path,
        },
    }

    missing = []
    lib = report["library"]
    if lib["backgroundFiles"] == 0:
        missing.append("缺少场景背景图（运行 link 对接已有素材库，或 fetch --backgrounds 拉取）")
    if lib["spineLocalReady"] == 0 and not spine_runtime_ok:
        missing.append("缺少 Spine 立绘与 Spine 3.6 Runtime（link --eidolon <外部运行库> 或 fetch --outfits）")
    elif not spine_runtime_ok:
        missing.append("未配置 Spine 3.6 Runtime（在 config.local.json 设置 eidolon_root 以启用浏览器骨骼立绘渲染）")
    if lib["soundFiles"] == 0:
        missing.append("缺少 BGM 与音效（运行 link 对接已有素材库，或 fetch --sounds / --opentracks）")
    if not report["localConfig"]["ffmpegReady"]:
        missing.append("未在 PATH 或 config.local.json 中检测到 ffmpeg（导出成片必需）")
    report["missing"] = missing
    report["readyForStage"] = lib["backgroundFiles"] > 0 and (lib["spineLocalReady"] > 0 or eidolon_spine_ok) and spine_runtime_ok
    return report


def format_status(report: dict) -> str:
    lib = report["library"]
    eid = report["eidolon"]
    ev = report["eventviewer"]
    cfg = report["localConfig"]
    lib_line = f"{lib['mode']} -> {lib['target']}" if lib["mode"] == "linked" else lib["mode"]
    ev_line = f"{'已就绪' if ev['ready'] else '未安装'} ({ev['mode']}{(' -> ' + ev['target']) if ev['mode'] == 'linked' else ''})"
    lines = [
        "=== 怪文书本地工作台 · 素材状态体检 ===",
        f"工作台目录：{report['workbenchRoot']}",
        f"素材库 library/：{lib_line}",
        f"  - 场景背景：{lib['backgroundFiles']} 个文件（索引 {lib['backgroundsIndexed']} 条）",
        f"  - Spine 立绘：{lib['spineLocalReady']} 套本地衣装（目录索引 {lib['outfitsIndexed']} 条，缩略图 {lib['thumbnails']} 张）",
        f"  - BGM / 音效：{lib['soundFiles']} 个音频（索引 BGM {lib['bgmIndexed']} 首 / SE {lib['seIndexed']} 条 / 候选 {lib['soundCandidates']} 条）",
        f"  - 角色参考音：{lib['voiceReferenceChars']} 位角色，共 {lib['voiceReferenceFiles']} 条 WAV",
        f"  - 剪影 / 演出预设 / 共享图：剪影 {lib['silhouettes']} / 预设 {lib['actingPresets']} / 共享 {lib['sharedFiles']}",
        f"  - 扩展库：游戏背景对号 {lib['gameBgFiles']} / 原作台词 {lib['canonFiles']} / Irodori LoRA {lib['irodoriLoraFiles']}",
        f"外部运行库（Spine 3.6 Runtime 与默认角色表）：{'已配置' if eid['configured'] else '未配置'}"
        + (f" ({eid['path']})" if eid["path"] else ""),
        f"  - spine-webgl.js：{'OK' if eid['spineRuntimeReady'] else '缺失'} | characters.toml：{'OK' if eid['charactersRosterReady'] else '缺失'} | 默认立绘源：{'OK' if eid['sourceSpineReady'] else '缺失'}",
        f"EventViewer（游戏 ADV 预览）：{ev_line}",
        f"本地配置：config.local.json={'有' if cfg['configLocalExists'] else '无'} | voices.local.json={'有' if cfg['voicesLocalExists'] else '无'}（已映射 {cfg['mappedFishVoices']} 位）",
        f"渲染依赖：Playwright={'OK' if cfg['playwrightReady'] else '未配置'} | FFmpeg={'OK' if cfg['ffmpegReady'] else '缺失'}",
    ]
    if report["missing"]:
        lines.append("")
        lines.append("待补全项：")
        for item in report["missing"]:
            lines.append(f"  - {item}")
    else:
        lines.append("")
        lines.append("状态：核心素材与依赖已就绪，可直接启动 server.py 预览或渲染。")
    return "\n".join(lines)


def init_workspace(root: Path = ROOT, *, with_templates: bool = False) -> dict:
    """初始化标准 library/ 骨架目录，并可选生成被 git 忽略的本地配置模板。"""
    library = root / "library"
    if is_link_or_junction(library):
        raise ValueError("素材库已链接，请先解除链接再初始化")
    created_dirs = []
    for rel in LIBRARY_DIRS:
        folder = library / rel
        if any(is_link_or_junction(p) for p in (folder, folder.parent)):
            raise ValueError("素材目录已链接，无法初始化：" + rel)
        if not folder.exists():
            folder.mkdir(parents=True, exist_ok=True)
            created_dirs.append(str(folder.relative_to(root).as_posix()))

    created_files = []
    bundled = root.parent / "assets"
    defaults = {
        "silhouettes": ("producer.png", "president.png", "nurse.png"),
        "acting-presets": ("mano.json", "hiori.json", "fuyuko.json", "hinana.json", "luca.json"),
    }
    for group, names in defaults.items():
        for name in names:
            src, dst = bundled / group / name, library / group / name
            if src.is_file() and not _exists_or_link(dst):
                shutil.copyfile(src, dst)
                created_files.append(dst.relative_to(root).as_posix())
    for name in ("stage-placeholder.jpg", "hero-sky.jpg", "hero-sky-dark.jpg", "empty-feather.png", "emblem-wing.png"):
        src, dst = root / "web/assets/ui" / name, library / "shared/starter" / name
        if src.is_file() and not _exists_or_link(dst):
            shutil.copyfile(src, dst)
            created_files.append(dst.relative_to(root).as_posix())
    index = bundled / "silhouettes/silhouettes.example.json"
    if index.is_file() and not _exists_or_link(library / "silhouettes.json"):
        shutil.copyfile(index, library / "silhouettes.json")
        created_files.append("library/silhouettes.json")
    if with_templates:
        for example_name, local_name in (
            ("config.local.example.json", "config.local.json"),
            ("voices.local.example.json", "voices.local.json"),
        ):
            src = root / example_name
            dst = root / local_name
            if src.is_file() and not dst.exists():
                shutil.copyfile(src, dst)
                created_files.append(local_name)
    return {"createdDirs": created_dirs, "createdFiles": created_files}


def update_local_config(root: Path, updates: dict[str, str], *, dry_run: bool = False) -> dict:
    """增量更新 config.local.json，保留用户既有设置，不写入任何密钥或音色 ID。"""
    clean = {k: v for k, v in updates.items() if v is not None}
    if not clean:
        return {"updated": False, "keys": []}
    cfg_path = root / "config.local.json"
    existing = _read_json(cfg_path, {})
    if not isinstance(existing, dict):
        existing = {}
    merged = {**existing, **clean}
    if not dry_run:
        _write_json(cfg_path, merged)
    return {"updated": True, "path": str(cfg_path), "keys": sorted(clean.keys()), "dryRun": dry_run}


def link_assets(
    source: Path,
    *,
    root: Path = ROOT,
    eidolon: Path | None = None,
    eventviewer: Path | None = None,
    link_eventviewer: bool = True,
    playwright_module: Path | None = None,
    browser_cache: Path | None = None,
    browser_executable: Path | None = None,
    export_ffmpeg: Path | None = None,
    force: bool = False,
    dry_run: bool = False,
) -> dict:
    """将本机已有素材库（以及可选 EventViewer / 外部运行库）对接到当前工作台。"""
    resolved = resolve_source_paths(source)
    actions = []
    actions.append(create_dir_link(root / "library", resolved["library"], force=force, dry_run=dry_run))

    ev_src = Path(eventviewer).expanduser().resolve() if eventviewer else resolved["eventviewer"]
    if link_eventviewer and ev_src is not None and ev_src.is_dir():
        actions.append(
            create_dir_link(root / "work" / "vendor" / "eventviewer", ev_src, force=force, dry_run=dry_run)
        )

    cfg_updates: dict[str, str] = {}
    if eidolon is not None:
        eid_path = Path(eidolon).expanduser().resolve()
        if not eid_path.is_dir():
            raise FileNotFoundError(f"指定的外部运行库目录不存在：{eidolon}")
        cfg_updates["eidolon_root"] = eid_path.as_posix()
    if playwright_module is not None:
        pw_path = Path(playwright_module).expanduser().resolve()
        if not pw_path.is_file():
            raise FileNotFoundError(f"指定的 playwright_module 文件不存在：{playwright_module}")
        cfg_updates["playwright_module"] = pw_path.as_posix()
    if browser_cache is not None:
        cfg_updates["browser_cache"] = Path(browser_cache).expanduser().resolve().as_posix()
    if browser_executable is not None:
        cfg_updates["browser_executable"] = Path(browser_executable).expanduser().resolve().as_posix()
    if export_ffmpeg is not None:
        cfg_updates["export_ffmpeg"] = Path(export_ffmpeg).expanduser().resolve().as_posix()

    cfg_result = update_local_config(root, cfg_updates, dry_run=dry_run)
    return {"actions": actions, "config": cfg_result}


def unlink_assets(root: Path = ROOT, *, dry_run: bool = False) -> dict:
    """安全解除 workbench/library 与 work/vendor/eventviewer 的软链/目录联接。"""
    results = []
    for target in (root / "library", root / "work" / "vendor" / "eventviewer"):
        if is_link_or_junction(target):
            results.append(remove_dir_link(target, dry_run=dry_run))
        elif target.exists():
            results.append({"path": str(target), "action": "skipped-real-dir"})
        else:
            results.append({"path": str(target), "action": "missing"})
    return {"results": results}


def fetch_assets(args: argparse.Namespace) -> dict:
    """按需限频拉取合法外部素材到本机 library/（单连接限频，产物不进仓库）。"""
    steps = []
    if args.all_basic or args.backgrounds:
        steps.append(("backgrounds", f"ShinyBG 场景背景（上限 {args.limit} 张，1 req/s）"))
    if args.all_basic or args.outfits:
        steps.append(("outfits", "ShinyColorsDB 衣装目录索引（仅索引，不批量下载骨骼）"))
    if args.outfit:
        steps.append(("outfit", f"ShinyColorsDB 单套 Spine 衣装：{args.outfit}"))
    if args.all_basic or args.sounds is not None:
        ids = args.sounds if args.sounds else None
        desc = f"游戏 BGM：{', '.join(ids)}" if ids else "游戏 BGM 基础包（001–012）"
        steps.append(("sounds", desc))
    if args.all_basic or args.opentracks:
        steps.append(("opentracks", f"OpenTracks 免费商用 BGM 候选索引（每情绪 {args.pages} 页）"))
    if args.canon:
        steps.append(("canon", f"社区汉化原作双语台词：{args.canon}（上限 {args.canon_limit} 篇）"))
    if args.references:
        steps.append(("references", f"角色参考语音：{args.references}（目标 {args.seconds} 秒）"))

    if not steps:
        raise ValueError("请至少指定一项拉取内容（如 --all-basic / --backgrounds / --outfits / --sounds / --opentracks）")

    if args.dry_run:
        return {"dryRun": True, "steps": [{"kind": k, "desc": d} for k, d in steps]}

    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))

    done = []
    for kind, desc in steps:
        print(f"[fetch] {desc}", flush=True)
        if kind == "backgrounds":
            import sync_assets
            done.append({"kind": kind, "result": sync_assets.sync_backgrounds(limit=args.limit)})
        elif kind == "outfits":
            import sync_assets
            done.append({"kind": kind, "result": sync_assets.sync_outfit_index()})
        elif kind == "outfit":
            import sync_assets
            done.append({"kind": kind, "result": sync_assets.download_outfit(args.outfit)})
        elif kind == "sounds":
            import sync_assets
            done.append({"kind": kind, "result": sync_assets.sync_sounds(ids=args.sounds or None)})
        elif kind == "opentracks":
            import opentracks
            opentracks.index(SimpleNamespace(pages=args.pages))
            done.append({"kind": kind, "result": "indexed"})
        elif kind == "canon":
            import canon_lines
            canon_lines.index()
            done.append({"kind": kind, "result": canon_lines.fetch(args.canon, limit=args.canon_limit)})
        elif kind == "references":
            import sync_assets
            done.append({"kind": kind, "result": sync_assets.sync_references([args.references], target_seconds=args.seconds)})
    return {"dryRun": False, "completed": done}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gws.py assets",
        description="本地工作台素材对接、体检与按需拉取工具（仅操作本机被 git 忽略的素材目录）",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_status = sub.add_parser("status", help="体检当前本地素材库、Spine Runtime 与配置状态")
    p_status.add_argument("--json", action="store_true", help="以 JSON 格式输出体检结果")

    p_init = sub.add_parser("init", help="初始化 library/ 并安装原创示例（可选生成本地配置模板）")
    p_init.add_argument("--with-templates", action="store_true", help="若 config.local.json / voices.local.json 不存在则按模板创建")

    p_link = sub.add_parser("link", help="软链/目录联接已有本机素材库到 workbench/library")
    p_link.add_argument("--from", dest="source", required=True, help="已有素材库路径（支持原项目根目录、studio/ 或 library/）")
    p_link.add_argument("--eidolon", default=None, help="本机外部运行库目录路径（写入 config.local.json）")
    p_link.add_argument("--eventviewer", default=None, help="手动指定本地 EventViewer 目录（默认自动探测同级 work/vendor/eventviewer）")
    p_link.add_argument("--no-eventviewer", action="store_true", help="跳过 EventViewer 目录联接")
    p_link.add_argument("--playwright", dest="playwright_module", default=None, help="本机 playwright/index.mjs 路径")
    p_link.add_argument("--browser-cache", default=None, help="Playwright 浏览器缓存目录")
    p_link.add_argument("--browser-executable", default=None, help="Chromium 可执行文件路径")
    p_link.add_argument("--ffmpeg", dest="export_ffmpeg", default=None, help="自定义 ffmpeg 路径（留空默认用 PATH 中的 ffmpeg）")
    p_link.add_argument("--force", action="store_true", help="若目标已是其他软链/联接，强制切换指向（绝不覆盖非空实体目录）")
    p_link.add_argument("--dry-run", action="store_true", help="仅预览计划动作，不修改磁盘")

    p_unlink = sub.add_parser("unlink", help="安全解除 library/ 与 EventViewer 的软链/目录联接（不删除源数据）")
    p_unlink.add_argument("--dry-run", action="store_true", help="仅预览动作，不修改磁盘")

    p_fetch = sub.add_parser("fetch", help="按需限频拉取外部公开来源素材到本机 library/")
    p_fetch.add_argument("--all-basic", action="store_true", help="拉取基础背景 + 衣装目录 + 基础游戏 BGM + OpenTracks 候选索引")
    p_fetch.add_argument("--backgrounds", action="store_true", help="从 ShinyBG 拉取场景背景")
    p_fetch.add_argument("--limit", type=int, default=36, help="背景拉取上限（默认 36）")
    p_fetch.add_argument("--outfits", action="store_true", help="从 ShinyColorsDB 同步衣装目录索引")
    p_fetch.add_argument("--outfit", default=None, help="按 ID 下载单套 Spine 衣装（如 stand/1040010010）")
    p_fetch.add_argument("--sounds", nargs="*", default=None, help="下载游戏 BGM（不带参数默认 001–012，或指定如 001 002）")
    p_fetch.add_argument("--opentracks", action="store_true", help="建立 OpenTracks 免费 BGM 候选索引")
    p_fetch.add_argument("--pages", type=int, default=2, help="OpenTracks 每个情绪分类抓取页数（默认 2）")
    p_fetch.add_argument("--canon", default=None, help="拉取指定角色的社区汉化原作双语台词（如 mano）")
    p_fetch.add_argument("--canon-limit", type=int, default=20, help="原作台词最多下载篇数（默认 20）")
    p_fetch.add_argument("--references", default=None, help="拉取指定角色参考音（如 mano）")
    p_fetch.add_argument("--seconds", type=int, default=35, help="参考音目标时长秒数（默认 35）")
    p_fetch.add_argument("--dry-run", action="store_true", help="仅预览将执行的拉取步骤，不发起网络请求")
    return parser


def main(argv: list[str] | None = None, *, root: Path = ROOT) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.cmd == "status":
            report = inspect_assets(root)
            if args.json:
                print(json.dumps(report, ensure_ascii=False, indent=2))
            else:
                print(format_status(report))
            return 0
        if args.cmd == "init":
            result = init_workspace(root, with_templates=args.with_templates)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.cmd == "link":
            result = link_assets(
                Path(args.source),
                root=root,
                eidolon=Path(args.eidolon) if args.eidolon else None,
                eventviewer=Path(args.eventviewer) if args.eventviewer else None,
                link_eventviewer=not args.no_eventviewer,
                playwright_module=Path(args.playwright_module) if args.playwright_module else None,
                browser_cache=Path(args.browser_cache) if args.browser_cache else None,
                browser_executable=Path(args.browser_executable) if args.browser_executable else None,
                export_ffmpeg=Path(args.export_ffmpeg) if args.export_ffmpeg else None,
                force=args.force,
                dry_run=args.dry_run,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.cmd == "unlink":
            result = unlink_assets(root, dry_run=args.dry_run)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.cmd == "fetch":
            result = fetch_assets(args)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
    except Exception as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
