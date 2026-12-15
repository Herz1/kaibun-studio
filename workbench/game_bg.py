"""Serial, resumable game background discovery and offline image matching.

Only indexed stories are requested; only their five-digit bg references may be
downloaded. This module never writes projects or source scripts.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import math
import os
import re
import time
import uuid
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

import core

ORIGIN = 'https://viewer.shinycolors.moe'
SCRIPT_URL = ORIGIN + '/json/'
IMAGE_URL = ORIGIN + '/images/event/bg/'
BG_ID = re.compile(r'[0-9]{5}\Z')
DEFAULT_TYPES = ('produce_events', 'produce_communications', 'game_event_communications', 'mypage_communications')
INTERVAL = 1.1
AUTO_SCORE = 88.0
AUTO_MARGIN = 8.0
RESAMPLE = Image.Resampling.LANCZOS


class DownloadStopped(RuntimeError):
    code = 'GAMEBG_DOWNLOAD_STOPPED'


def folder():
    return core.LIBRARY / 'game-bg'


def _now():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def _sha(content):
    return hashlib.sha256(content).hexdigest()


def _bytes(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        temp.write_bytes(content)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


@contextlib.contextmanager
def _guard(name):
    folder().mkdir(parents=True, exist_ok=True)
    path = folder() / (name + '.lock')
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise DownloadStopped(f'game-bg/{name}.lock 已存在，另一个任务可能正在运行；没有发出请求或改动映射。') from None
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(str(os.getpid()))
        yield
    finally:
        path.unlink(missing_ok=True)


class Downloader:
    """One connection, environment proxies, persisted pacing, two transport retries."""
    def __init__(self, request=None, clock=time.time, sleep=time.sleep):
        self.clock, self.sleep = clock, sleep
        self.session = None
        self.stopped = False
        if request is None:
            import requests
            self.session = requests.Session()
            self.session.trust_env = True
            self.session.headers['User-Agent'] = 'SC-GWS-gamebg/1.0 (serial; interval >= 1.1s)'
            adapter = requests.adapters.HTTPAdapter(pool_connections=1, pool_maxsize=1, max_retries=0, pool_block=True)
            self.session.mount('https://', adapter)
            request = lambda url: self.session.get(url, timeout=(15, 45), allow_redirects=False)
        self.request = request

    def get(self, url):
        import requests
        if self.stopped:
            raise DownloadStopped('本次下载已经停止，不再发送请求。')
        transient = (requests.exceptions.ConnectionError, requests.exceptions.Timeout, ConnectionError, TimeoutError)
        for attempt in range(3):
            state = folder() / 'request-state.json'
            last = core.read_json(state, {}).get('at')
            if isinstance(last, (int, float)) and math.isfinite(last):
                delay = max(0.0, INTERVAL - max(0.0, self.clock() - last))
                if delay:
                    self.sleep(delay)
            core.atomic_json(state, {'at': self.clock()})
            try:
                response = self.request(url)
            except transient as exc:
                if attempt < 2:
                    self.sleep(2.0 * (attempt + 1))
                    continue
                self.stopped = True
                # Do not expose proxy credentials embedded in transport exceptions.
                raise DownloadStopped(f'{type(exc).__name__}，两次重试后停止：{url}') from None
            except requests.exceptions.RequestException:
                self.stopped = True
                raise DownloadStopped('请求失败，停止下载：' + url) from None
            if response.status_code in (401, 403, 429):
                self.stopped = True
                raise DownloadStopped(f'HTTP {response.status_code}，立即停止且不重试：{url}')
            if response.status_code not in (200, 404):
                self.stopped = True
                raise DownloadStopped(f'HTTP {response.status_code}，停止下载：{url}')
            return response

    def close(self):
        if self.session is not None:
            self.session.close()


def select_stories(index, types=None, limit=400):
    """Balance types, then sample across the whole sorted range of each type."""
    from canon_lines import parse_index
    if type(limit) is not int or limit < 1:
        raise ValueError('limit 必须是正整数')
    if isinstance(types, str):
        types = [types]
    types = list(dict.fromkeys(t for part in (types or DEFAULT_TYPES) for t in part.split(',')))
    if any(not re.fullmatch(r'[a-z_]+', t) for t in types):
        raise ValueError('剧情类型必须是清单中的目录名')
    groups = {t: [] for t in types}
    for story in parse_index(index):
        kind = story['path'].split('/')[0]
        if kind in groups and story['path'] not in groups[kind]:
            groups[kind].append(story['path'])
    if any(not paths for paths in groups.values()):
        raise ValueError('清单中没有这些剧情类型：' + ', '.join(t for t, p in groups.items() if not p))
    quotas = dict.fromkeys(types, 0)
    remaining = min(limit, sum(map(len, groups.values())))
    while remaining:
        for kind in types:
            if remaining and quotas[kind] < len(groups[kind]):
                quotas[kind] += 1
                remaining -= 1
    sampled = {t: [paths[(2 * i + 1) * len(paths) // (2 * quotas[t])] for i in range(quotas[t])]
               for t, paths in groups.items()}
    return [sampled[t][i] for i in range(max(quotas.values())) for t in types if i < quotas[t]]


def _frames(raw):
    if isinstance(raw, bytes):
        raw = json.loads(raw.decode('utf-8-sig'))
    if isinstance(raw, dict):
        raw = next((raw[k] for k in ('frames', 'data', 'tracks') if k in raw), None)
    if not isinstance(raw, list) or any(not isinstance(f, dict) for f in raw):
        raise ValueError('剧情 JSON 必须是帧数组或含 frames/data/tracks 的对象')
    return raw


def _rebuild_refs(download_times):
    previous = core.read_json(folder() / 'refs.json', {}).get('scripts', {})
    scripts, backgrounds, errors = {}, {}, []
    base = folder() / 'scripts'
    for path in sorted(base.rglob('*.json')):
        try:
            core.contained(base, path)
            relative = path.relative_to(base).as_posix()
            if not re.fullmatch(r'[a-z_]+/[A-Za-z0-9_/-]+\.json', relative) or '..' in relative:
                raise ValueError('剧情缓存路径无效')
            raw = path.read_bytes()
            frames = _frames(raw)
            digest = _sha(raw)
            old = previous.get(relative, {})
            scripts[relative] = {'url': SCRIPT_URL + relative, 'sha256': digest, 'frames': len(frames),
                                 'downloadedAt': download_times.get(relative) or
                                 (old.get('downloadedAt') if old.get('sha256') == digest else None)}
            positions = {}
            for i, frame in enumerate(frames):
                bid = frame.get('bg')
                if isinstance(bid, str) and BG_ID.fullmatch(bid):
                    positions.setdefault(bid, []).append(i)
            for bid, indices in positions.items():
                item = backgrounds.setdefault(bid, {'count': 0, 'sources': []})
                item['count'] += len(indices)
                item['sources'].append({'path': relative, 'url': SCRIPT_URL + relative,
                                        'count': len(indices), 'frames': indices})
        except (OSError, ValueError) as exc:
            errors.append({'path': path.relative_to(base).as_posix(), 'reason': str(exc)})
    result = {'version': 1, 'origin': ORIGIN, 'updatedAt': _now(), 'scripts': scripts,
              'backgrounds': dict(sorted(backgrounds.items())), 'errors': errors}
    core.atomic_json(folder() / 'refs.json', result)
    return result


def collect(types=None, limit=400, downloader=None):
    index = core.read_json(core.LIBRARY / 'canon/story-index.json')
    if index is None:
        raise ValueError('缺少 library/canon/story-index.json；先由沙箱外运行 gws.py canon index')
    selected = select_stories(index, types, limit)
    downloaded = skipped = requested = 0
    missing, times, failure = [], {}, None
    with _guard('download'):
        own = downloader is None
        downloader = downloader or Downloader()
        finished = False
        try:
            for relative in selected:
                path = core.contained(folder() / 'scripts', relative)
                if path.is_file():
                    try:
                        _frames(path.read_bytes())
                        skipped += 1
                        continue
                    except (OSError, ValueError):
                        pass  # Corrupt partial caches do not count as completed.
                requested += 1
                response = downloader.get(SCRIPT_URL + relative)
                if response.status_code == 404:
                    missing.append(relative)
                    continue
                _frames(response.content)
                _bytes(path, response.content)
                times[relative] = _now()
                downloaded += 1
            finished = True
        except (DownloadStopped, OSError, ValueError) as exc:
            failure = str(exc)
        finally:
            if own:
                downloader.close()
            refs = _rebuild_refs(times)
            report = {'selected': len(selected), 'selectedByType': dict(Counter(p.split('/')[0] for p in selected)),
                      'downloaded': downloaded, 'skipped': skipped, 'requested': requested, 'missing': missing,
                      'cachedScripts': len(refs['scripts']), 'backgrounds': len(refs['backgrounds']),
                      'stopped': failure or (None if finished else 'interrupted'), 'at': _now()}
            core.atomic_json(folder() / 'collect.json', report)
        if failure:
            raise DownloadStopped(failure + '；已保存剧情、refs.json 与 collect.json')
    return report


def _image(content):
    with Image.open(io.BytesIO(content)) as image:
        image.load()
        return ImageOps.exif_transpose(image).convert('RGB')


def _index_image(bid, content, old, reference, downloaded=False):
    image = _image(content)
    thumbnail = image.resize((320, max(1, round(image.height * 320 / image.width))), RESAMPLE)
    buf = io.BytesIO()
    thumbnail.save(buf, 'JPEG', quality=85)
    _bytes(folder() / 'thumbnails' / (bid + '.jpg'), buf.getvalue())
    downloaded_at = _now() if downloaded else old.get('downloadedAt')
    if not downloaded_at:
        cached = folder() / 'images' / (bid + '.jpg')
        downloaded_at = (datetime.fromtimestamp(cached.stat().st_mtime).astimezone().isoformat(timespec='seconds')
                         if cached.is_file() else _now())
    return {'id': bid, 'status': 'downloaded', 'sourceUrl': IMAGE_URL + bid + '.jpg',
            'sha256': _sha(content), 'bytes': len(content), 'width': image.width, 'height': image.height,
            'downloadedAt': downloaded_at,
            'file': 'images/' + bid + '.jpg', 'thumbnail': 'thumbnails/' + bid + '.jpg',
            'references': reference}


def fetch(limit=None, min_count=1, downloader=None):
    if (limit is not None and (type(limit) is not int or limit < 1)) or type(min_count) is not int or min_count < 1:
        raise ValueError('limit 和 min-count 必须是正整数')
    refs = core.read_json(folder() / 'refs.json', {}).get('backgrounds', {})
    selected = sorted((bid for bid, row in refs.items() if BG_ID.fullmatch(bid) and row.get('count', 0) >= min_count),
                      key=lambda bid: (-refs[bid]['count'], bid))
    if not selected:
        raise ValueError('没有符合条件的剧情背景编号；请先运行 gamebg collect')
    with _guard('download'):
        index = core.read_json(folder() / 'index.json', {'version': 1, 'items': {}})
        own = downloader is None
        downloader = downloader or Downloader()
        downloaded = skipped = requested = missing = 0
        failure = None
        finished = False
        try:
            for bid in selected:
                old = index['items'].get(bid, {})
                path = core.contained(folder() / 'images', bid + '.jpg')
                if path.is_file():
                    try:
                        content = path.read_bytes()
                        if old.get('sha256') and old['sha256'] != _sha(content):
                            raise ValueError('缓存校验不一致')
                        index['items'][bid] = _index_image(bid, content, old, refs[bid])
                        skipped += 1
                        continue
                    except (OSError, ValueError):
                        pass
                if old.get('status') == 'missing':
                    missing += 1
                    continue
                if limit is not None and requested >= limit:
                    break
                requested += 1
                response = downloader.get(IMAGE_URL + bid + '.jpg')
                if response.status_code == 404:
                    index['items'][bid] = {'id': bid, 'status': 'missing', 'httpStatus': 404,
                                           'sourceUrl': IMAGE_URL + bid + '.jpg', 'checkedAt': _now(), 'references': refs[bid]}
                    missing += 1
                else:
                    entry = _index_image(bid, response.content, old, refs[bid], downloaded=True)
                    _bytes(path, response.content)
                    index['items'][bid] = entry
                    downloaded += 1
                index['updatedAt'] = _now()
                core.atomic_json(folder() / 'index.json', index)
            finished = True
        except (DownloadStopped, OSError, ValueError) as exc:
            failure = str(exc)
        finally:
            if own:
                downloader.close()
            report = {'selected': len(selected), 'downloaded': downloaded, 'skipped': skipped, 'requested': requested,
                      'missing': missing, 'limitReached': limit is not None and requested >= limit,
                      'stopped': failure or (None if finished else 'interrupted'), 'at': _now()}
            index.update(origin=ORIGIN, updatedAt=_now(), lastFetch=report)
            core.atomic_json(folder() / 'index.json', index)
        if failure:
            raise DownloadStopped(failure + '；已保存背景图与 index.json')
    return report


def _catalog():
    return core.read_json(core.LIBRARY / 'backgrounds.json', [])


def _source(value, backgrounds):
    item = next((b for b in backgrounds if value in (b.get('id'), b.get('url'))), None)
    result = dict(item) if item is not None else {}
    result.setdefault('id', str(value))
    result.setdefault('url', str(value))
    result.setdefault('name', Path(str(value)).name)
    return result


def _non_game(source):
    path = unquote(urlsplit(source.get('url') or '').path)
    origin = source.get('origin', '')
    return (path.startswith(('/media/outputs/', '/outputs/', 'outputs/', '/media/library/shared/', 'library/shared/')) or
            (bool(origin) and origin.lower() not in ('shinybg', 'game', 'shinycolors')))


def resolve_background(scene, backgrounds, mappings=None):
    """Read map first; pending rows have gameBg=None and never enter ADV tracks."""
    value = scene.get('background') or ''
    source = _source(value, backgrounds)
    result = {'id': source['id'], 'gameBg': None, 'status': 'none', 'reason': ''}
    if _non_game(source):
        return dict(result, reason='非游戏背景（封面、输出图或分享/重绘素材），ADV 背景保持留空。')
    mappings = core.read_json(folder() / 'map.json', {}) if mappings is None else mappings
    row = mappings.get(source['id'], {})
    result['status'] = row.get('status', 'none')
    if row.get('status') in ('auto', 'manual') and isinstance(row.get('gameBg'), str) and BG_ID.fullmatch(row['gameBg']):
        return dict(result, gameBg=row['gameBg'])
    if row.get('status') == 'rejected':
        return dict(result, reason='人工否决游戏背景映射，ADV 背景保持留空。')
    # Preserve already explicit game IDs; hashes and titles are never guessed.
    for raw in (scene.get('advBackgroundId'), source.get('gameId'), source.get('advId')):
        if isinstance(raw, str) and BG_ID.fullmatch(raw):
            return dict(result, gameBg=raw, status='explicit')
    for raw in (value, source.get('originalUrl', ''), source.get('sourceUrl', '')):
        match = re.search(r'/images/event/bg/([0-9]{5})\.jpg$', unquote(urlsplit(str(raw)).path))
        if match:
            return dict(result, gameBg=match[1], status='explicit')
    return dict(result, reason=row.get('reason') or '没有已确认的游戏背景映射；请 collect → fetch → match 后核对联系表。')


def sources(project=None):
    backgrounds = _catalog()
    result = {}
    for item in backgrounds:
        value = item.get('id') or item.get('url')
        if value:
            source = _source(value, backgrounds)
            result[source['id']] = source
    if project:
        import review
        for scene in review.table(project)['scenes']:
            if not scene.get('background'):
                continue
            item = _source(scene['background'], backgrounds)
            result.setdefault(item['id'], item).setdefault('usedBy', []).append({'project': project, 'scene': scene['index']})
    return result


def _local_image(source):
    url = source.get('url') or ''
    if urlsplit(url).scheme or urlsplit(url).netloc:
        raise ValueError('匹配只读取本机素材，不联网读取图片')
    return core.asset_path(url)


def _lab(rgb):
    rgb = np.where(rgb > .04045, ((rgb + .055) / 1.055) ** 2.4, rgb / 12.92)
    xyz = rgb @ np.array([[.4124564, .3575761, .1804375], [.2126729, .7151522, .0721750],
                          [.0193339, .1191920, .9503041]]).T / np.array([.95047, 1, 1.08883])
    f = np.where(xyz > (6 / 29) ** 3, np.cbrt(xyz), xyz / (3 * (6 / 29) ** 2) + 4 / 29)
    return np.stack((116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])), axis=-1)


def features(image):
    """3% border crop, dHash/pHash, spatial Lab and normalized structure."""
    if not isinstance(image, Image.Image):
        image = _image(Path(image).read_bytes())
    image = image.convert('RGB')
    dx, dy = round(image.width * .03), round(image.height * .03)
    image = image.crop((dx, dy, image.width - dx, image.height - dy))
    grey = image.convert('L')
    dh = np.asarray(grey.resize((9, 8), RESAMPLE), dtype=float)
    small = np.asarray(grey.resize((32, 32), RESAMPLE), dtype=float)
    dct = np.cos(np.pi * (2 * np.arange(32)[None, :] + 1) * np.arange(8)[:, None] / 64)
    low = (dct @ small @ dct.T).ravel()[1:]
    structure = np.asarray(grey.resize((64, 36), RESAMPLE), dtype=float).ravel()
    structure -= structure.mean()
    norm = np.linalg.norm(structure)
    return {'dh': (dh[:, 1:] > dh[:, :-1]).ravel(), 'ph': low > np.median(low),
            'lab': _lab(np.asarray(image.resize((16, 9), RESAMPLE), dtype=float) / 255),
            'structure': structure / norm if norm > 1e-8 else structure, 'texture': float(structure.std())}


def similarity(left, right):
    hashed = .5 * (np.mean(left['dh'] == right['dh']) + np.mean(left['ph'] == right['ph']))
    delta = float(np.linalg.norm(left['lab'] - right['lab'], axis=-1).mean())
    color = math.exp(-delta / 30)
    ncc = float(np.clip(np.dot(left['structure'], right['structure']), 0, 1))
    score = 100 * (.35 * hashed + .25 * color + .4 * ncc)
    return {'score': round(float(score), 4), 'hashScore': round(float(hashed) * 100, 4),
            'labDistance': round(delta, 4), 'structure': round(ncc, 5)}


def rank(left, games):
    candidates = sorted((dict(gameBg=bid, **similarity(left, right)) for bid, right in games.items()),
                        key=lambda row: (-row['score'], row['gameBg']))[:3]
    top = candidates[0]['score'] if candidates else None
    margin = round(top - candidates[1]['score'], 4) if len(candidates) > 1 else 0.0
    confirmed = (len(candidates) > 1 and top > AUTO_SCORE and margin >= AUTO_MARGIN and left['texture'] >= 4)
    return {'gameBg': candidates[0]['gameBg'] if confirmed else None, 'score': top, 'margin': margin,
            'status': 'auto' if confirmed else 'manual' if candidates else 'none', 'candidates': candidates,
            'reason': '' if confirmed else '待人工核对：分数、领先差距、纹理或候选数量不足。' if candidates else '尚无已下载的游戏背景。'}


def _games():
    result, errors = {}, []
    for bid, item in core.read_json(folder() / 'index.json', {}).get('items', {}).items():
        if not BG_ID.fullmatch(bid) or item.get('status') != 'downloaded':
            continue
        try:
            path = core.contained(folder() / 'images', bid + '.jpg')
            content = path.read_bytes()
            if item.get('sha256') != _sha(content):
                raise ValueError('sha256 校验不一致')
            result[bid] = features(_image(content))
        except (OSError, ValueError) as exc:
            errors.append({'gameBg': bid, 'reason': str(exc)})
    return result, errors


def match(project=None, by='codex'):
    import review
    review._by(by)
    with _guard('map'):
        mappings = core.read_json(folder() / 'map.json', {})
        games, errors = _games()
        selected = sources(project)
        for sid, source in selected.items():
            old = mappings.get(sid, {})
            row = {'source': source, 'by': by, 'at': _now(), 'nonGame': _non_game(source),
                   'gameBg': None, 'score': None, 'margin': 0.0, 'status': 'none', 'candidates': []}
            try:
                if row['nonGame']:
                    row['reason'] = '非游戏背景（封面、输出图或分享/重绘素材），不作游戏编号匹配。'
                else:
                    path = _local_image(source)
                    content = path.read_bytes()
                    row.update(rank(features(_image(content)), games), sourceSha256=_sha(content))
            except (OSError, ValueError) as exc:
                row['reason'] = '本机原图不可用于匹配：' + str(exc)
            # A new batch of candidates must not undo an explicit human decision.
            if old.get('status') == 'rejected' or (old.get('status') == 'manual' and old.get('gameBg') and not row['nonGame']):
                row.update({k: old[k] for k in ('gameBg', 'score', 'status', 'by', 'at', 'reason') if k in old})
                row['matchedAt'] = _now()
            mappings[sid] = row
        core.atomic_json(folder() / 'map.json', mappings)
    return {'file': str(folder() / 'map.json'), 'sources': len(selected), 'games': len(games),
            'statuses': dict(Counter(mappings[s]['status'] for s in selected)),
            'confirmed': sum(bool(mappings[s].get('gameBg')) and mappings[s]['status'] in ('auto', 'manual') for s in selected),
            'errors': errors, 'threshold': AUTO_SCORE, 'minMargin': AUTO_MARGIN}


def set_mapping(shinybg_id, bid, by='codex'):
    import review
    review._by(by)
    if bid != 'none' and not BG_ID.fullmatch(bid):
        raise ValueError('背景编号必须为保留前导零的5位数字，或 none')
    with _guard('map'):
        mappings = core.read_json(folder() / 'map.json', {})
        source = _source(shinybg_id, _catalog())
        sid = source['id']
        if sid not in sources() and sid not in mappings:
            raise ValueError('未知的 ShinyBG/工程背景；先运行 gamebg match --project ID')
        old = mappings.get(sid, {})
        source = old.get('source', source)
        if bid != 'none':
            if _non_game(source):
                raise ValueError('非游戏背景不能设置游戏编号')
            entry = core.read_json(folder() / 'index.json', {}).get('items', {}).get(bid, {})
            path = core.contained(folder() / 'images', bid + '.jpg')
            if entry.get('status') != 'downloaded' or not path.is_file() or entry.get('sha256') != _sha(path.read_bytes()):
                raise ValueError('该编号尚未下载或校验失败；只能确认已收集并下载的候选')
        score = next((c['score'] for c in old.get('candidates', []) if c['gameBg'] == bid), None)
        row = dict(old, source=source, gameBg=None if bid == 'none' else bid, score=score,
                   margin=old.get('margin', 0), status='rejected' if bid == 'none' else 'manual',
                   candidates=old.get('candidates', []), by=by, at=_now(),
                   reason='人工否决映射。' if bid == 'none' else '人工确认映射。')
        mappings[sid] = row
        core.atomic_json(folder() / 'map.json', mappings)
    return {'shinybgId': sid, **row}


def _font():
    font_dir = Path(os.environ.get('WINDIR', '')) / 'Fonts'
    for path in (font_dir/'msyh.ttc', font_dir/'meiryo.ttc', font_dir/'arial.ttf'):
        if Path(path).is_file():
            return ImageFont.truetype(path, 14)
    return ImageFont.load_default()


def sheet(output, status='manual'):
    if status not in ('manual', 'auto', 'all'):
        raise ValueError('status 必须是 manual、auto 或 all')
    path = core.contained(core.ROOT, Path(output).resolve())
    if path.suffix.lower() not in ('.jpg', '.jpeg') or not any(path.is_relative_to(p) for p in (core.WORK, core.OUTPUTS)):
        raise ValueError('联系表请输出到 studio/work 或 outputs 下的 .jpg 文件')
    mappings = core.read_json(folder() / 'map.json')
    if mappings is None:
        raise ValueError('尚无映射结果，请先运行 gamebg match')
    rows = [(sid, row) for sid, row in sorted(mappings.items()) if status == 'all' or row['status'] == status]
    width, row_height, top = 1320, 244, 42
    canvas = Image.new('RGB', (width, top + max(1, len(rows)) * row_height), '#202630')
    draw, font = ImageDraw.Draw(canvas), _font()
    draw.text((12, 10), f'GAME BACKGROUNDS | {status} | {len(rows)} rows | auto > {AUTO_SCORE}, margin >= {AUTO_MARGIN}', font=font, fill='white')

    def tile(image_path, x, y, title, detail):
        draw.rectangle((x, y, x + 317, y + 178), fill='#10151d')
        try:
            image = _image(image_path.read_bytes())
            image.thumbnail((317, 178), RESAMPLE)
            canvas.paste(image, (x + (317 - image.width) // 2, y + (178 - image.height) // 2))
        except (OSError, ValueError):
            draw.text((x + 12, y + 75), 'NO IMAGE', font=font, fill='#bbbbbb')
        draw.text((x, y + 184), title, font=font, fill='white')
        draw.text((x, y + 205), detail, font=font, fill='#b6cce5')

    for i, (sid, row) in enumerate(rows):
        y = top + i * row_height
        try:
            original = _local_image(row.get('source') or _source(sid, _catalog()))
        except ValueError:
            original = folder() / 'no-image'
        tile(original, 10, y, sid[:38], f"{row['status']} | chosen={row.get('gameBg') or '-'} | margin={row.get('margin', 0):.2f}")
        for j in range(3):
            candidate = (row.get('candidates') or [])[j:j + 1]
            x = 340 + j * 326
            if candidate:
                c = candidate[0]
                bid = c['gameBg']
                if not BG_ID.fullmatch(bid):
                    continue
                tile(core.contained(folder() / 'images', bid + '.jpg'), x, y,
                     f"#{j + 1} {bid} | score={c['score']:.2f}" + (' SELECTED' if bid == row.get('gameBg') else ''),
                     f"hash={c['hashScore']:.1f} | Lab={c['labDistance']:.1f} | NCC={c['structure']:.3f}")
            else:
                tile(folder() / 'no-image', x, y, f'#{j + 1} -', 'No downloaded candidate')
    if not rows:
        draw.text((12, top + 20), 'No entries for this status.', font=font, fill='white')
    buf = io.BytesIO()
    canvas.save(buf, 'JPEG', quality=90)
    _bytes(path, buf.getvalue())
    return {'file': str(path), 'rows': len(rows), 'status': status, 'width': canvas.width, 'height': canvas.height}
