"""Provenance-first player-shared asset intake and redraw briefs (no generation)."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import datetime
from pathlib import Path

import asset_imports
import core

KINDS = ('background', 'cg', 'ui', 'icon', 'bgm', 'se', 'other')


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def root():
    return core.LIBRARY / 'shared'


def setup():
    for name in ('inbox', 'assets'):
        (root() / name).mkdir(parents=True, exist_ok=True)


def manifest():
    return core.read_json(root() / 'manifest.json', [])


def suggest(info):
    if info['mediaType'] == 'audio':
        return 'bgm' if info['seconds'] >= 30 else 'se'
    width, height = info['width'], info['height']
    if max(width, height) <= 256:
        return 'icon'
    if info['transparent'] or max(width, height) <= 640:
        return 'ui'
    if width >= 960 and abs(width / height - 16 / 9) < .15:
        return 'background'
    return 'cg'


def scan():
    setup()
    items = []
    for path in sorted((root() / 'inbox').iterdir()):
        if not path.is_file():
            continue
        try:
            info = asset_imports.inspect(path)
            items.append({'file': str(path), 'suggestion': suggest(info), **info})
        except Exception as exc:
            items.append({'file': str(path), 'suggestion': 'other', 'error': str(exc)[:300]})
    return {'inbox': str(root() / 'inbox'), 'items': items,
            'message': '按尺寸、透明度、时长建议；CG 与背景需人工确认。来源说明为必填。'}


def import_asset(path, kind, source, *, tags=None, sharer='', license_note='', redraw=False, prompt='', original_id=None):
    if not isinstance(source, str) or not source.strip():
        raise ValueError('来源说明必填（谁在哪里分享的）')
    if kind not in KINDS:
        raise ValueError('未知分享素材类型')
    path = Path(path).resolve()
    info = asset_imports.inspect(path)
    if (kind in ('background', 'cg', 'ui', 'icon') and info['mediaType'] != 'image') or (kind in ('bgm', 'se') and info['mediaType'] != 'audio'):
        raise ValueError('文件类型不匹配')
    digest = sha256(path)
    setup()
    with asset_imports.guard():
        items = manifest()
        existing = next((a for a in items if a['sha256'] == digest), None)
        if existing:
            if redraw and existing.get('originalId') != original_id:
                raise ValueError('文件已入库，不能覆盖原有派生关系')
            return {'duplicate': True, 'asset': existing}
        asset_imports.check_limit(info, kind)
        identity = 'shared-' + digest[:24]
        target = root() / 'assets' / (identity + info['suffix'])
        if redraw:
            original = next((a for a in items if a['id'] == original_id), None)
            if original is None:
                raise ValueError('原图 ID 不存在')
            n = 1
            while (root() / 'assets' / f'{original_id}-redraw-{n}.png').exists():
                n += 1
            # A generated file may already be at its reserved output path.
            if path.parent == (root() / 'assets').resolve() and re.fullmatch(re.escape(original_id) + r'-redraw-\d+\.png', path.name):
                target = path
            else:
                target = root() / 'assets' / f'{original_id}-redraw-{n}.png'
            if info['suffix'] != '.png':
                raise ValueError('重绘结果应为 PNG')
        copied = target.resolve() != path
        if target.exists() and copied:
            raise ValueError('目标文件已存在，未覆盖：' + str(target))
        entry = {'id': identity, 'originalFilename': path.name, 'kind': kind,
                 'path': str(target.relative_to(core.LIBRARY)).replace('\\', '/'),
                 'url': core.media_url('library', target.relative_to(core.LIBRARY)), 'sha256': digest,
                 **{k: v for k, v in info.items() if k != 'suffix'},
                 'source': source.strip(), 'sharer': sharer, 'license': license_note,
                 'tags': list(tags or []), 'redraw': bool(redraw), 'prompt': prompt,
                 'originalId': original_id, 'importedAt': datetime.now().astimezone().isoformat()}
        registered = None
        try:
            if copied:
                shutil.copyfile(path, target)
                if sha256(target) != digest:
                    raise ValueError('原文件在入库时发生变化，请重试')
            if kind in ('background', 'cg', 'bgm', 'se'):
                registered = asset_imports.register(target, kind, identity=identity, name=path.name, tags=entry['tags'],
                                      metadata={'origin': 'shared', 'shared': True, 'redraw': bool(redraw),
                                                'sourceDescription': entry['source'], 'sharedAssetId': identity})
            core.atomic_json(root() / 'manifest.json', items + [entry])
            core.invalidate_catalog()
        except Exception:
            if registered:
                # A manifest failure must not leave a selectable dangling file.
                imports_path = core.LIBRARY / 'imports.json'
                core.atomic_json(imports_path, [a for a in core.read_json(imports_path, []) if a['id'] != identity])
                level_path = core.LIBRARY / 'audio_levels.json'
                levels = core.read_json(level_path, {})
                level = levels.pop(registered['url'], None)
                if level:
                    core.atomic_json(level_path, levels)
                    if level.get('previewUrl') and level['previewUrl'] != registered['url']:
                        preview = core.asset_path(level['previewUrl'])
                        if preview.is_relative_to(core.WORK):
                            preview.unlink(missing_ok=True)
                            preview.with_name(preview.name + '.json').unlink(missing_ok=True)
            if copied:
                target.unlink(missing_ok=True)
            raise
        return {'duplicate': False, 'asset': entry}


def redraw_brief(ids, style, output, mode='composition'):
    if not str(style).strip():
        raise ValueError('请提供重绘风格要求')
    if mode not in ('composition', 'clarity', 'palette'):
        raise ValueError('重绘模式无效')
    target = core.contained(core.ROOT / 'briefs', Path(output).resolve())
    assets = {a['id']: a for a in manifest()}
    selected = []
    for identity in dict.fromkeys(ids):
        item = assets.get(identity)
        if not item or item['mediaType'] != 'image':
            raise ValueError('请选择已入库的图片：' + identity)
        selected.append(item)
    modes = {'composition': '保留原图构图与主要物体位置', 'clarity': '只提升清晰度，保留构图、物体与配色', 'palette': '只参考原图配色，重新设计构图与内容'}
    lines = ['# 分享素材重绘简报', '', '使用 imagegen 技能；先查看每张本机原图，再生成。',
             '不得加入 logo、文字、水印。保留来源和派生记录，不覆盖原文件。', '', '风格：' + style, '模式：' + modes[mode], '']
    plans = []
    for item in selected:
        n = 1
        while (root() / 'assets' / f'{item["id"]}-redraw-{n}.png').exists():
            n += 1
        destination = root() / 'assets' / f'{item["id"]}-redraw-{n}.png'
        prompt = f'{style}；{modes[mode]}；目标尺寸 {item["width"]}×{item["height"]}；不得加入 logo、文字、水印。'
        lines += ['## ' + item['id'], '原图：' + str(core.LIBRARY / item['path']),
                  '来源：' + item['source'], f'目标尺寸：{item["width"]}×{item["height"]}',
                  '输出：' + str(destination), '提示词：' + prompt,
                  f'登记：python -B gws.py assets register-redraw {item["id"]} "{destination}"', '']
        plans.append({'originalId': item['id'], 'output': str(destination), 'prompt': prompt, 'mode': mode})
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text('\n'.join(lines), 'utf8')
    core.atomic_json(target.with_suffix('.json'), {'assets': plans})
    # Durable prompt metadata lets register-redraw retain the exact generated brief.
    core.atomic_json(root() / 'redraw-plans.json', core.read_json(root() / 'redraw-plans.json', []) + plans)
    return {'file': str(target), 'assets': plans}


def register_redraw(identity, path, prompt=None):
    original = next((a for a in manifest() if a['id'] == identity), None)
    if not original or original['mediaType'] != 'image':
        raise ValueError('原图 ID 不存在')
    plans = core.read_json(root() / 'redraw-plans.json', [])
    plan = next((p for p in reversed(plans) if p['originalId'] == identity and Path(p['output']).resolve() == Path(path).resolve()), {})
    prompt = prompt or plan.get('prompt')
    if not prompt:
        raise ValueError('找不到重绘提示词；先生成 redraw-brief 或使用 --prompt 登记实际提示词')
    return import_asset(path, original['kind'], original['source'], tags=original['tags'],
                        sharer=original['sharer'], license_note=original['license'],
                        redraw=True, prompt=prompt, original_id=identity)
