"""Shared validation/registration for /api/import and player-shared assets."""
from __future__ import annotations

import contextlib
import math
import os
import shutil
import threading
import time
import uuid
from pathlib import Path

import core

LOCK = threading.RLock()
LOCAL = threading.local()
IMAGE_SUFFIXES = {'.png', '.jpg', '.jpeg', '.webp', '.gif'}
AUDIO_SUFFIXES = {'.mp3', '.wav', '.ogg', '.flac', '.m4a', '.opus', '.aac'}


@contextlib.contextmanager
def guard():
    with LOCK:
        if getattr(LOCAL, 'depth', 0):
            yield
            return
        directory = core.WORK / 'locks'
        directory.mkdir(parents=True, exist_ok=True)
        lock = directory / 'asset-import.lock'
        try:
            fd = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
        except FileExistsError:
            raise ValueError('另一项素材入库正在运行，请稍后重试') from None
        try:
            with os.fdopen(fd, 'w') as stream:
                stream.write(str(os.getpid()))
            LOCAL.depth = 1
            yield
        finally:
            LOCAL.depth = 0
            lock.unlink(missing_ok=True)


def inspect(path):
    path = Path(path)
    if not path.is_file():
        raise ValueError('素材文件不存在：' + str(path))
    from PIL import Image, UnidentifiedImageError
    try:
        with Image.open(path) as im:
            im.load()
            width, height = im.size
            alpha = ('A' in im.getbands() and im.getchannel('A').getextrema()[0] < 255) or 'transparency' in im.info
            suffix = { 'JPEG': '.jpg', 'PNG': '.png', 'WEBP': '.webp', 'GIF': '.gif' }.get(im.format, '.png')
            return {'mediaType': 'image', 'width': width, 'height': height,
                    'transparent': bool(alpha), 'suffix': suffix, 'bytes': path.stat().st_size}
    except UnidentifiedImageError:
        pass
    result = core.run(['ffprobe', '-v', 'error', '-show_entries',
                       'stream=codec_type:format=duration,format_name', '-of', 'json', str(path)], capture_output=True)
    import json
    info = json.loads(result.stdout)
    streams = info.get('streams', [])
    if not any(s.get('codec_type') == 'audio' for s in streams) or any(s.get('codec_type') == 'video' for s in streams):
        raise ValueError('需要可读取的图片或纯音频')
    seconds = float(info['format']['duration'])
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError('音频时长无效')
    formats = info['format'].get('format_name', '').split(',')
    suffix = next((v for k, v in [('wav', '.wav'), ('mp3', '.mp3'), ('flac', '.flac'), ('ogg', '.ogg'),
                                 ('mov', '.m4a'), ('aac', '.aac')] if k in formats), path.suffix.lower())
    if suffix not in AUDIO_SUFFIXES:
        raise ValueError('不支持的音频容器')
    return {'mediaType': 'audio', 'seconds': seconds, 'suffix': suffix, 'bytes': path.stat().st_size}


def check_limit(info, kind):
    if kind in ('bgm', 'se'):
        import sound_cache
        preview = math.ceil(info.get('seconds', 0) * 24000 * 1.08) + 131072 if kind == 'bgm' else 0
        if sound_cache.usage()['usedBytes'] + info['bytes'] + preview > sound_cache.LIMIT:
            raise ValueError('导入会超过 1.5 GB 配乐与音效素材上限')


def _valid_voice_characters() -> set[str]:
    extra = core.read_json(core.LIBRARY / 'public_voices.json', [])
    return {c['id'] for c in core.characters()} | {
        v['id'] for v in extra if isinstance(v, dict) and v.get('id')}


def _retry_busy_file(operation, *args, **kwargs):
    for attempt in range(4):
        try:
            return operation(*args, **kwargs)
        except PermissionError:
            if attempt == 3:
                raise ValueError('音频文件正在被占用，请暂停播放后重试') from None
            time.sleep(.05)


def _safe_unlink(path: Path):
    _retry_busy_file(path.unlink, missing_ok=True)


def _prune_voice_profile(character: str, rel_file: str):
    path = core.LIBRARY / 'voice_profiles.json'
    profiles = core.read_json(path, {})
    files = profiles.get(character, {}).get('files') or []
    if rel_file in files:
        profiles[character]['files'] = [f for f in files if f != rel_file]
        core.atomic_json(path, profiles)


def _library_folder(*parts):
    # 允许素材库本身是目录联接，但不能通过子目录联接改写其他目录。
    folder = core.LIBRARY.resolve().joinpath(*parts)
    if folder.resolve() != folder:
        raise ValueError('路径超出素材目录')
    return folder


def _import_source(item):
    return core.contained(_library_folder('imports'), core.asset_path(item['url']))


def _voice_file(character, filename):
    if (not isinstance(filename, str) or not filename or '..' in filename
            or any(ch in filename for ch in '/\\:\0') or Path(filename).name != filename
            or Path(filename).suffix.lower() != '.wav'):
        raise ValueError('参考音频文件名无效')
    folder = _library_folder('voices', character)
    path = core.contained(folder, filename)
    if path != folder / filename:
        raise ValueError('参考音频文件名无效')
    return path


def _convert_voice(source, destination):
    core.run(['ffmpeg', '-y', '-v', 'error', '-i', str(source), '-t', '120',
              '-ar', '48000', '-ac', '1', str(destination)], capture_output=True)


def _remove_preview(level):
    if not level or not level.get('previewUrl'):
        return
    preview = core.asset_path(level['previewUrl'])
    # 静音素材的预览可能直接指向原文件，只能清理工作目录内的缓存。
    if preview.is_relative_to(core.WORK.resolve()):
        _safe_unlink(preview)
        _safe_unlink(preview.with_name(preview.name + '.json'))


def register(path, kind, *, identity=None, name=None, tags=None, character=None, category=None, metadata=None):
    """Register a validated, already-installed library file under the common lock."""
    path = core.contained(core.LIBRARY, Path(path).resolve())
    info = inspect(path)
    if kind not in ('background', 'cg', 'bgm', 'se', 'voice'):
        raise ValueError('素材类型无效')
    if info['mediaType'] != ('image' if kind in ('background', 'cg') else 'audio'):
        raise ValueError('文件类型不匹配')
    identity = core.safe_id(identity or uuid.uuid4().hex)
    item = {'id': identity, 'name': name or path.name, 'url': core.media_url('library', path.relative_to(core.LIBRARY.resolve())),
            'tags': tags if tags is not None else ['自备素材'], 'origin': 'import',
            'kind': 'background' if kind == 'cg' else kind, **(metadata or {})}
    if kind == 'cg':
        item['assetKind'] = 'cg'
    item.update({k: info[k] for k in ('width', 'height', 'seconds') if k in info})
    levels = None
    destination = None
    try:
        if kind == 'bgm':
            item['category'] = 'galgame-music' if category == 'galgame-music' else 'imported-music'
            from music import normalize
            levels = normalize(item['url'])
        if kind == 'voice':
            character = core.safe_id(character)
            if character not in _valid_voice_characters():
                raise ValueError('请选择有效角色')
            destination = _voice_file(character, identity + '.wav')
            destination.parent.mkdir(parents=True, exist_ok=True)
            _convert_voice(path, destination)
            item['character'] = character
        if kind in ('bgm', 'se'):
            from sound_cache import usage, LIMIT
            # The installed source is not in imports.json yet.
            if usage()['usedBytes'] + path.stat().st_size > LIMIT:
                raise ValueError('素材与缓存超过 1.5 GB 上限')
        if levels:
            all_levels = core.read_json(core.LIBRARY / 'audio_levels.json', {})
            all_levels[item['url']] = levels
            core.atomic_json(core.LIBRARY / 'audio_levels.json', all_levels)
        items = core.read_json(core.LIBRARY / 'imports.json', [])
        if not any(i['id'] == identity for i in items):
            core.atomic_json(core.LIBRARY / 'imports.json', items + [item])
        core.invalidate_catalog()
        return item
    except Exception:
        if destination:
            destination.unlink(missing_ok=True)
        _remove_preview(levels)
        raise


def import_bytes(raw, name, kind, **options):
    suffix = Path(name).suffix.lower()
    allowed = IMAGE_SUFFIXES if kind in ('background', 'cg') else AUDIO_SUFFIXES
    if kind not in ('background', 'cg', 'bgm', 'se', 'voice') or suffix not in allowed:
        raise ValueError('文件类型不匹配')
    with guard():
        identity = uuid.uuid4().hex
        path = _library_folder('imports') / (identity + suffix)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            path.write_bytes(raw)
            info = inspect(path)
            check_limit(info, kind)
            return register(path, kind, identity=identity, name=Path(name).name, **options)
        except Exception:
            path.unlink(missing_ok=True)
            raise


def _find_import(items, asset_id, voice_only=False):
    for item in items:
        if item.get('id') == asset_id and (not voice_only or item.get('kind') == 'voice'):
            return item
    raise ValueError('找不到该手动导入的参考音频' if voice_only else '找不到该手动导入素材')


def _remove_sound_metadata(item):
    path = core.LIBRARY / 'audio_levels.json'
    levels = core.read_json(path, {})
    if item['url'] in levels:
        _remove_preview(levels.pop(item['url']))
        core.atomic_json(path, levels)
    path = core.LIBRARY / 'music_bindings.json'
    bindings = core.read_json(path, {})
    if item['id'] in bindings.values():
        core.atomic_json(path, {k: v for k, v in bindings.items() if v != item['id']})


def _delete_voice_files(source: Path, wav: Path):
    if not source.is_file() or not wav.is_file():
        _safe_unlink(wav)
        _safe_unlink(source)
        return
    # 备份最长 120 秒的转码文件，避免任一文件被占用时丢失原始上传。
    backup = wav.with_name(uuid.uuid4().hex + '.tmp')
    try:
        _retry_busy_file(shutil.copyfile, wav, backup)
        _safe_unlink(wav)
    except Exception:
        _safe_unlink(backup)
        raise
    try:
        _safe_unlink(source)
    except Exception:
        backup.replace(wav)
        raise
    _safe_unlink(backup)


def delete_import(asset_id: str, *, voice_only=False) -> dict:
    with guard():
        asset_id = core.safe_id(asset_id)
        path = core.LIBRARY / 'imports.json'
        items = core.read_json(path, [])
        item = _find_import(items, asset_id, voice_only)
        source = _import_source(item)
        kind = item.get('kind')
        if kind == 'voice':
            character = core.safe_id(item.get('character', ''))
            wav = _voice_file(character, asset_id + '.wav')
            _delete_voice_files(source, wav)
            _prune_voice_profile(character, f'{character}/{asset_id}.wav')
        else:
            _safe_unlink(source)
            if kind in ('bgm', 'se'):
                _remove_sound_metadata(item)
        labels_path = core.LIBRARY / 'labels.json'
        labels = core.read_json(labels_path, {})
        if asset_id in labels:
            del labels[asset_id]
            core.atomic_json(labels_path, labels)
        items.remove(item)
        core.atomic_json(path, items)
        core.invalidate_catalog()
        return {'ok': True, 'id': asset_id, 'kind': kind, 'character': item.get('character'),
                'name': item.get('name')}


def reassign_voice_import(asset_id: str, target_character: str) -> dict:
    with guard():
        asset_id = core.safe_id(asset_id)
        target_character = core.safe_id(target_character)
        if target_character not in _valid_voice_characters():
            raise ValueError('请选择有效角色')
        path = core.LIBRARY / 'imports.json'
        items = core.read_json(path, [])
        item = _find_import(items, asset_id, voice_only=True)
        old = core.safe_id(item.get('character', ''))
        result = {'ok': True, 'moved': old != target_character, 'from': old, 'to': target_character, 'item': item}
        if old == target_character:
            return result

        filename = asset_id + '.wav'
        src = _voice_file(old, filename)
        dst = _voice_file(target_character, filename)
        if dst.exists():
            raise ValueError('目标角色已有同名参考音频')
        source = _import_source(item)
        has_wav = src.is_file()
        if not has_wav and not source.is_file():
            raise ValueError('原参考音频文件已丢失，无法转移')
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            if has_wav:
                shutil.copy2(src, dst)
                _safe_unlink(src)
            else:
                _convert_voice(source, dst)
            item['character'] = target_character
            core.atomic_json(path, items)
        except Exception:
            # 旧文件被占用或索引写入失败时，恢复原状，保留至少一份完整音频。
            if has_wav and not src.exists():
                shutil.copy2(dst, src)
            dst.unlink(missing_ok=True)
            raise
        _prune_voice_profile(old, f'{old}/{filename}')
        core.invalidate_catalog()
        return result


def synced_voice_references(character: str) -> list[dict]:
    character = core.safe_id(character)
    path = _library_folder('voices', character) / 'manifest.json'
    references = []
    for row in core.read_json(path, []):
        try:
            if isinstance(row, dict) and _voice_file(character, row.get('file')).is_file():
                references.append(row)
        except ValueError:
            continue
    return references


def delete_synced_voice_reference(character: str, filename: str) -> dict:
    with guard():
        character = core.safe_id(character)
        target = _voice_file(character, filename)
        path = target.parent / 'manifest.json'
        manifest = core.read_json(path, [])
        remaining = [r for r in manifest if r.get('file') != filename]
        if len(remaining) == len(manifest) and not target.is_file():
            raise ValueError('找不到该参考音频')
        if target.is_file():
            _safe_unlink(target)
        if path.exists():
            core.atomic_json(path, remaining)
        _prune_voice_profile(character, f'{character}/{filename}')
        core.invalidate_catalog()
        return {'ok': True, 'character': character, 'file': filename}


def clear_voice_references(character: str, scope: str = 'imported') -> dict:
    with guard():
        character = core.safe_id(character)
        if scope not in ('imported', 'all'):
            raise ValueError('清空范围无效')
        items = core.read_json(core.LIBRARY / 'imports.json', [])
        imported = [item for item in items if item.get('kind') == 'voice' and item.get('character') == character]
        # 先校验整批路径。全清也只处理清单登记的 WAV，保留其他文件。
        for item in imported:
            _import_source(item)
            _voice_file(character, core.safe_id(item['id']) + '.wav')
        synced = {}
        if scope == 'all':
            path = _library_folder('voices', character) / 'manifest.json'
            for row in core.read_json(path, []):
                filename = row.get('file')
                synced[filename] = _voice_file(character, filename)
        for item in imported:
            delete_import(item['id'], voice_only=True)
        for filename, target in synced.items():
            _safe_unlink(target)
            _prune_voice_profile(character, f'{character}/{filename}')
        if synced:
            core.atomic_json(path, [])
        core.invalidate_catalog()
        return {'ok': True, 'character': character, 'scope': scope, 'removed': len(imported) + len(synced)}
