"""Shared validation/registration for /api/import and player-shared assets."""
from __future__ import annotations

import contextlib
import math
import os
import shutil
import threading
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


def register(path, kind, *, identity=None, name=None, tags=None, character=None, category=None, metadata=None):
    """Register a validated, already-installed library file under the common lock."""
    path = core.contained(core.LIBRARY, Path(path).resolve())
    info = inspect(path)
    if kind not in ('background', 'cg', 'bgm', 'se', 'voice'):
        raise ValueError('素材类型无效')
    if info['mediaType'] != ('image' if kind in ('background', 'cg') else 'audio'):
        raise ValueError('文件类型不匹配')
    identity = core.safe_id(identity or uuid.uuid4().hex)
    item = {'id': identity, 'name': name or path.name, 'url': core.media_url('library', path.relative_to(core.LIBRARY)),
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
            if character not in {c['id'] for c in core.characters()}:
                raise ValueError('请选择有效角色')
            destination = core.LIBRARY / 'voices' / character / (identity + '.wav')
            destination.parent.mkdir(parents=True, exist_ok=True)
            core.run(['ffmpeg', '-y', '-v', 'error', '-i', str(path), '-t', '120', '-ar', '48000', '-ac', '1', str(destination)], capture_output=True)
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
        if levels and levels.get('previewUrl'):
            preview = core.asset_path(levels['previewUrl'])
            if preview.is_relative_to(core.WORK):
                preview.unlink(missing_ok=True)
                preview.with_name(preview.name + '.json').unlink(missing_ok=True)
        raise


def import_bytes(raw, name, kind, **options):
    suffix = Path(name).suffix.lower()
    allowed = IMAGE_SUFFIXES if kind in ('background', 'cg') else AUDIO_SUFFIXES
    if kind not in ('background', 'cg', 'bgm', 'se', 'voice') or suffix not in allowed:
        raise ValueError('文件类型不匹配')
    with guard():
        identity = uuid.uuid4().hex
        path = core.LIBRARY / 'imports' / (identity + suffix)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            path.write_bytes(raw)
            info = inspect(path)
            check_limit(info, kind)
            return register(path, kind, identity=identity, name=Path(name).name, **options)
        except Exception:
            path.unlink(missing_ok=True)
            raise
