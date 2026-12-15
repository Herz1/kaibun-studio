"""Opt-in, serial community translation downloads and local bilingual search."""
from __future__ import annotations

import contextlib
import csv
import io
import json
import os
import re
import threading
import time
import unicodedata
from datetime import datetime
from pathlib import Path

import core

INDEX_URL = 'https://raw.githubusercontent.com/biuuu/ShinyColors/gh-pages/story.json'
CSV_URL = 'https://raw.githubusercontent.com/biuuu/ShinyColors/gh-pages/data/story/{uid}.csv'
LOCK = threading.RLock()


class DownloadStopped(RuntimeError):
    code = 'CANON_DOWNLOAD_STOPPED'


def folder():
    return core.LIBRARY / 'canon'


def character(value):
    value = str(value)
    result = next((c for c in core.characters() if c['id'] == value or str(c['idolId']) == value), None)
    staff = {'producer': ('プロデューサー', '制作人', ['プロデューサー']),
             'president': ('天井努', '社长', ['天井努', '社長']),
             'narrator': ('off', '旁白', ['off', 'ナレーション'])}
    if result is None and value in staff:
        name, zh, speakers = staff[value]
        result = {'id': value, 'idolId': None, 'name': name, 'nameZh': zh, 'short': name, 'speakers': speakers}
    if not result:
        raise ValueError('找不到角色：' + value)
    return result


def parse_index(value):
    """Upstream main.js _getCSVUrl consumes an array of [path, hash] pairs."""
    if isinstance(value, dict) and 'stories' in value:
        value = value['stories']
    pairs = value.items() if isinstance(value, dict) else value
    if not isinstance(pairs, (list, tuple)) and not isinstance(value, dict):
        raise ValueError('剧情清单应为 [路径, hash] 数组')
    result = []
    for entry in pairs:
        if not isinstance(entry, (list, tuple)) or len(entry) != 2:
            raise ValueError('剧情清单条目无效')
        path, uid = entry
        if (not isinstance(path, str) or not re.fullmatch(r'[A-Za-z0-9_/-]+\.json', path)
                or '..' in path or path.startswith('/') or not isinstance(uid, str)
                or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', uid)):
            raise ValueError('剧情路径或 hash 无效')
        result.append({'path': path, 'hash': uid})
    return sorted(result, key=lambda x: x['path'])


def filter_stories(stories, idol_id, story_type=None):
    result = []
    for story in stories:
        parts = story['path'].split('/')
        if story_type and parts[0] != story_type:
            continue
        stem = Path(parts[-1]).stem
        # Standard nine/twelve-digit communication IDs encode the three-digit idol
        # after the first category digit (100100101 -> 001). Never substring
        # match "1" against arbitrary IDs, nor enumerate possible IDs.
        match = re.fullmatch(r'\d(\d{3})(?:\d{5}|\d{8})', stem)
        explicit = any(p == f'{int(idol_id):03d}' for p in parts[1:-1])
        if explicit or (match and int(match[1]) == int(idol_id)):
            result.append(story)
    return result


def parse_csv(text, story_path):
    if isinstance(text, bytes):
        text = text.decode('utf-8-sig')
    rows = list(csv.reader(io.StringIO(text.lstrip('\ufeff'), newline='')))
    translator = next((r[1] for r in rows if len(r) > 1 and r[0].strip() in ('译者', '翻譯', 'translator', 'translater')), '')
    result = []
    for row in rows:
        if not row or not row[0].strip() or row[0].strip().lower() in ('id', 'info', '译者', '翻譯', 'translator', 'translater'):
            continue
        if len(row) < 4:
            raise ValueError('CSV 少于四列：' + story_path + '/' + row[0])
        def newlines(value):
            return value.replace('\\r\\n', '\n').replace('\\n', '\n').replace('\r\n', '\n')
        result.append({'story': story_path, 'id': row[0], 'speaker': row[1],
                       'ja': newlines(row[2]), 'zh': newlines(row[3]), 'translator': translator})
    return result


@contextlib.contextmanager
def download_guard():
    """One downloader across HTTP jobs and CLI processes; no parallel sessions."""
    with LOCK:
        folder().mkdir(parents=True, exist_ok=True)
        lock = folder() / 'download.lock'
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise DownloadStopped('另一个原作台词下载正在运行（canon/download.lock）') from None
        try:
            with os.fdopen(fd, 'w') as stream:
                stream.write(str(os.getpid()))
            yield
        finally:
            lock.unlink(missing_ok=True)


class Downloader:
    def __init__(self, request=None, clock=time.time, sleep=time.sleep):
        self.clock, self.sleep = clock, sleep
        self.session = None
        if request is None:
            import requests
            self.session = requests.Session()
            self.session.headers['User-Agent'] = 'SC-GWS-local-canon/1.0 (serial; 1 request/second)'
            request = lambda url: self.session.get(url, timeout=(15, 60), allow_redirects=False)
        self.request = request

    def get(self, url):
        state_path = folder() / 'request-state.json'
        last = core.read_json(state_path, {}).get('at')
        if last is not None:
            self.sleep(max(0, 1.0 - (self.clock() - float(last))))
        # Persist the start even when transport fails, so the next CLI is paced.
        core.atomic_json(state_path, {'at': self.clock()})
        response = self.request(url)
        status = response.status_code
        if status in (403, 429):
            raise DownloadStopped(f'HTTP {status}，立即停止；未重试或继续：{url}')
        if status != 200:
            raise DownloadStopped(f'HTTP {status}，停止下载：{url}')
        content = response.content
        if content.lstrip().lower().startswith((b'<!doctype', b'<html')):
            raise DownloadStopped('来源返回网页，停止下载：' + url)
        return content

    def close(self):
        if self.session:
            self.session.close()


def index(downloader=None):
    with download_guard():
        own = downloader is None
        downloader = downloader or Downloader()
        try:
            raw = json.loads(downloader.get(INDEX_URL).decode('utf-8-sig'))
            stories = parse_index(raw)
            value = {'source': INDEX_URL, 'downloadedAt': datetime.now().astimezone().isoformat(),
                     'stories': [[s['path'], s['hash']] for s in stories]}
            core.atomic_json(folder() / 'story-index.json', value)
            return {'stories': len(stories), 'file': str(folder() / 'story-index.json'), 'source': INDEX_URL}
        finally:
            if own:
                downloader.close()


def fetch(value, limit=20, story_type=None, downloader=None, progress=None):
    c = character(value)
    if c['idolId'] is None:
        raise ValueError('该说话人没有独立偶像剧情编号；先按偶像下载剧情，再运行 canon search ' + c['id'])
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('limit 应为 1–1000')
    if story_type and not re.fullmatch(r'[a-z_]+', story_type):
        raise ValueError('剧情类型无效')
    cached = core.read_json(folder() / 'story-index.json')
    if cached is None:
        raise ValueError('未下载剧情清单，请先从审片台下载')
    all_stories = filter_stories(parse_index(cached), c['idolId'], story_type)
    selected = all_stories[:limit]
    downloaded = skipped = 0
    rows = []
    failure = None
    with download_guard():
        own = downloader is None
        downloader = downloader or Downloader()
        try:
            for story in selected:
                path = folder() / 'story' / (story['hash'] + '.csv')
                if path.is_file():
                    skipped += 1
                else:
                    try:
                        content = downloader.get(CSV_URL.format(uid=story['hash']))
                        parse_csv(content, story['path'])  # Validate before publishing.
                        path.parent.mkdir(parents=True, exist_ok=True)
                        temp = path.with_suffix('.partial')
                        temp.write_bytes(content)
                        temp.replace(path)
                        downloaded += 1
                    except (OSError, RuntimeError, ValueError) as exc:
                        failure = str(exc)
                        break
                if progress:
                    progress('原作台词：' + story['path'])
            # Rebuild from every cached story for this character. A smaller fetch
            # or a different --type never discards previously downloaded rows.
            for story in filter_stories(parse_index(cached), c['idolId']):
                path = folder() / 'story' / (story['hash'] + '.csv')
                if path.is_file():
                    rows.extend(parse_csv(path.read_bytes(), story['path']))
            target = folder() / 'lines' / (c['id'] + '.jsonl')
            target.parent.mkdir(parents=True, exist_ok=True)
            temp = target.with_suffix('.partial')
            temp.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows), 'utf-8')
            temp.replace(target)
            report = {'character': c['id'], 'matchedStories': len(all_stories), 'selected': len(selected),
                      'downloaded': downloaded, 'skipped': skipped, 'lines': len(rows),
                      'source': INDEX_URL, 'stopped': failure}
            core.atomic_json(folder() / ('fetch-' + c['id'] + '.json'), report)
            if failure:
                raise DownloadStopped(failure + f'；已保存 {downloaded} 份 CSV、{len(rows)} 行及 fetch 报告')
            return report
        finally:
            if own:
                downloader.close()


def _norm(text):
    return ''.join(c for c in unicodedata.normalize('NFKC', str(text)).casefold() if c.isalnum())


def _grams(text):
    return {text[i:i + 2] for i in range(max(0, len(text) - 1))} or set(text)


def _cached_rows(c):
    if c['idolId'] is None:
        paths = sorted((folder() / 'lines').glob('*.jsonl'))
    else:
        path = folder() / 'lines' / (c['id'] + '.jsonl')
        paths = [path] if path.exists() else []
    result, seen = [], set()
    for path in paths:
        for raw in path.read_text('utf8').splitlines():
            if raw.strip():
                row = json.loads(raw)
                key = (row['story'], row['id'])
                if key not in seen:
                    result.append(row); seen.add(key)
    return bool(paths), result


def search(value, query='', limit=3, similar=False):
    c = character(value)
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('limit 应为 1–1000')
    downloaded, rows = _cached_rows(c)
    if not downloaded:
        return {'character': c['id'], 'downloaded': False, 'items': [],
                'message': f'未缓存角色剧情：{c["id"] if c["idolId"] else "mano"}' +
                           ('（工作人员台词从已下载偶像剧情中检索）' if c['idolId'] is None else '')}
    names = {c.get('short'), c.get('name'), c.get('nameZh'), *(c.get('speakers') or [])}
    names = {_norm(n) for n in names if n}
    q = _norm(query)
    scored = []
    for row in rows:
        # Character stories contain other speakers; the sidebar is about this
        # character's own phrasing, never a producer line from the same story.
        if _norm(row['speaker']) not in names:
            continue
        texts = [_norm(row['ja']), _norm(row['zh'])]
        exact = not q or any(q in text for text in texts)
        if not similar and not exact:
            continue
        grams = _grams(q)
        overlap = max((len(grams & _grams(text)) / max(1, len(grams | _grams(text))) for text in texts), default=0)
        if similar and q and not exact and overlap == 0:
            continue
        scored.append((10 * int(exact) + overlap, row))
    scored.sort(key=lambda p: (-p[0], p[1]['story'], p[1]['id']))
    return {'character': c['id'], 'downloaded': True, 'items': [dict(row, score=round(score, 4)) for score, row in scored[:limit]],
            'message': '' if scored else '没有相近的已缓存台词。'}


def export(value, output=None):
    c = character(value)
    # -o is retained for the requested workflow, but cannot write text-library.
    target = core.OUTPUTS / 'export/canon' / (c['id'] + '.md')
    downloaded, rows = _cached_rows(c)
    if not downloaded:
        raise ValueError('未缓存角色剧情：' + c['id'])
    if c['idolId'] is None:
        names = {_norm(n) for n in c['speakers']}
        rows = [r for r in rows if _norm(r['speaker']) in names]
    lines = [f'# {c["nameZh"]} · 原作双语台词', '', '来源：社区汉化（biuuu/ShinyColors），仅供写作参考。',
             f'清单：{INDEX_URL}', '译文与原作权利归原权利人；由用户决定是否放入资料库。', '']
    previous = None
    for row in sorted(rows, key=lambda r: r['story']):
        if row['story'] != previous:
            lines += ['## ' + row['story'], '']
            previous = row['story']
        lines += [f'[{row["id"]}] {row["speaker"]} · 译者：{row["translator"] or "未署名"}',
                  '日：' + row['ja'], '中：' + row['zh'], '']
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text('\n'.join(lines), 'utf8')
    return {'file': str(target), 'lines': len(rows), 'requestedOutput': output,
            'message': '只导出到 outputs/export/canon；未写 text-library。'}
