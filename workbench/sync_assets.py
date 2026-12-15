"""Incremental, throttled ShinyBG / ShinyColorsDB importer. Never writes to eidolon-sc."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

import requests

from core import LIBRARY, WORK, atomic_json, characters, media_url, outfits, probe_audio, read_json, run

SESSION = requests.Session()
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
SESSION.mount('https://', HTTPAdapter(max_retries=Retry(total=3, backoff_factor=1.5, status_forcelist=[429, 500, 502, 503, 504])))
SESSION.headers['User-Agent'] = 'SC-Kaibunsho-local-studio/1.0 (incremental; one request per second)'
LAST = 0.0


def get(url, binary=False):
    global LAST
    time.sleep(max(0, 1 - (time.monotonic() - LAST)))
    LAST = time.monotonic()
    r = SESSION.get(url, timeout=(15, 60))
    r.raise_for_status()
    if binary:
        if r.content.lstrip().startswith((b'<!DOCTYPE', b'<html')):
            raise ValueError('素材源返回网页，已跳过：' + url)
        return r.content
    return r.json()


TAG_MAP = {'事務所': '事务所', 'レッスン': '练习室', '学校': '学校', '教室': '教室', '公園': '公园', '駅': '车站', '街': '街道', '住宅': '住宅', '部屋': '房间', '海': '海边', 'カフェ': '咖啡店', '日中': '白天', '夕': '黄昏', '夜': '夜晚', '雨': '下雨', '雪': '下雪', 'ステージ': '舞台', 'ライブ': '舞台', '病院': '医院', '収録': '录音棚', '屋上': '屋顶', 'オフィス': '办公室'}


def sync_backgrounds(limit=36, progress=print):
    source = get('https://scrapbox.io/api/pages/ShinyBG?limit=1000')
    atomic_json(WORK / 'shinybg-pages.json', source)
    existing = {x['id']: x for x in read_json(LIBRARY / 'backgrounds.json', [])}
    pages = [p for p in source['pages'] if p.get('image') and not p['title'].startswith(('Scrapbox', '書き方', '難読'))]
    preferred = ('事務所', 'レッスン', '学校', '教室', '公園', '住宅街', 'カフェ', '駅', '商店街', '屋上', '海岸')
    essential = ['事務所（日中）', '事務所（夜）', '事務所（夕方）', 'レッスン場（日中）', 'レッスン場（夕方）', '学校教室（日中）', '公園（日中）']
    for category in ('学校', '教室', '商店街', '駅', '海', '部屋', '住宅', '公園'):
        candidates = sorted((p['title'] for p in pages if category in p['title']), key=lambda title: (not ('日中' in title or '晴れ' in title), len(title), title))
        essential.extend(candidates[:3])
    pages.sort(key=lambda p: (essential.index(p['title']) if p['title'] in essential else 1000 if any(t in p['title'] for t in preferred) else 2000, p['title']))
    count = 0
    failures = []
    for page in pages:
        identity = 'bg-' + page['id']
        if identity in existing:
            continue
        if count >= limit:
            break
        url = page['image']
        if urlsplit(url).hostname not in ('scrapbox.io', 'gyazo.com', 'i.gyazo.com'):
            continue
        try:
            content = get(url, binary=True)
            from PIL import Image
            im = Image.open(io.BytesIO(content)).convert('RGB')
            if im.width < 480 or im.height < 250:
                continue
            path = LIBRARY / 'backgrounds' / (identity + '.jpg')
            path.parent.mkdir(parents=True, exist_ok=True)
            im.save(path, quality=95)
            text = page['title'] + ' ' + ' '.join(page.get('descriptions', []))
            tags = list(dict.fromkeys(v for k, v in TAG_MAP.items() if k in text))
            existing[identity] = {'id': identity, 'name': page['title'], 'url': media_url('library', 'backgrounds/' + path.name), 'tags': tags, 'origin': 'ShinyBG', 'sourceUrl': 'https://scrapbox.io/ShinyBG/' + quote(page['title']), 'originalUrl': url, 'width': im.width, 'height': im.height}
            count += 1
            atomic_json(LIBRARY / 'backgrounds.json', list(existing.values()))
            progress(f'场景图 {count}/{limit}：{page["title"]}')
        except Exception as exc:
            failures.append({'title': page['title'], 'error': str(exc)})
            progress('跳过背景：' + page['title'] + ' ' + str(exc)[:120])
    atomic_json(WORK / 'background-sync-report.json', {'downloaded': count, 'sourceCount': len(pages), 'failures': failures})
    return count


def sync_outfit_index(progress=print):
    result = {x['id']: x for x in read_json(LIBRARY / 'outfits.json', [])}
    for c in characters():
        cache = WORK / 'dresslists' / (c['id'] + '.json')
        dresses = read_json(cache) if cache.exists() and time.time() - cache.stat().st_mtime < 3600 else get(f'https://api.shinycolors.moe/spine/dresslist?idolId={c["idolId"]}')
        atomic_json(cache, dresses)
        for dress in dresses:
            for asset in (dress.get('assets') or {}).get('idols') or []:
                if asset['type'] not in ('stand', 'stand_costume'):
                    continue
                identity = asset['type'] + '/' + str(dress['enzaId'])
                result[identity] = {'id': identity, 'idolId': c['idolId'], 'name': dress.get('dressName') or c['name'], 'type': dress.get('dressType', ''), 'category': asset['type'], 'remotePath': asset.get('path') or f'spine/idols/{asset["type"]}/{dress["enzaId"]}/', 'available': False, 'origin': 'ShinyColorsDB', 'url': '', 'thumbnail': ''}
        atomic_json(LIBRARY / 'outfits.json', list(result.values()))
        progress(f'衣装目录：{c["nameZh"]} · {len(dresses)} 张卡')
    return len(result)


def sync_sounds(ids=None, progress=print):
    """IDs are the original game's BGM IDs, not an inferred OST track mapping."""
    existing = {x['id']: x for x in read_json(LIBRARY / 'sounds.json', [])}
    for identity in ids or [f'{i:03}' for i in range(1, 13)]:
        if not re.fullmatch(r'\d{3}', identity): raise ValueError('BGM 编号无效')
        key = 'game-bgm-' + identity
        if key in existing: continue
        url = 'https://viewer.shinycolors.moe/sounds/bgm/' + identity + '.m4a'
        try:
            data = get(url, binary=True)
            path = LIBRARY / 'sounds' / (key + '.m4a')
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            duration = probe_audio(path)
            existing[key] = {'id': key, 'name': '游戏 BGM ' + identity + ' · 待试听标注', 'kind': 'bgm', 'url': media_url('library', 'sounds/' + path.name), 'tags': ['游戏原声', '需试听'], 'origin': 'ShinyColorsDB EventViewer', 'sourceUrl': url, 'seconds': duration}
            atomic_json(LIBRARY / 'sounds.json', list(existing.values()))
            progress(f'BGM {identity} · {duration:.0f} 秒')
        except Exception as exc:
            progress(f'BGM {identity} 暂未下载：{exc}')
    return len(existing)


def download_outfit(identity, progress=print):
    item = next((x for x in outfits() if x['id'] == identity), None)
    if not item:
        raise ValueError('衣装不在已同步的目录中')
    if item['available']:
        return item
    remote = item['remotePath']
    if not re.fullmatch(r'spine/idols/(stand|stand_costume)/\d{10}/?', remote):
        raise ValueError('衣装路径格式无效')
    folder = LIBRARY / 'spine' / identity
    folder.mkdir(parents=True, exist_ok=True)
    files = ['data.json', 'data.atlas']
    for filename in files:
        path = folder / filename
        if path.exists():
            continue
        path.write_bytes(get('https://cf-static.shinycolors.moe/' + remote.rstrip('/') + '/' + filename, binary=True))
        progress('下载衣装：' + identity + '/' + filename)
    pages = re.findall(r'^([^\r\n]+\.(?:png|jpg|jpeg))\r?$', (folder / 'data.atlas').read_text('utf-8'), re.M)
    if not pages: raise ValueError('图集中没有贴图页')
    for filename in pages:
        if Path(filename).name != filename or '/' in filename or '\\' in filename: raise ValueError('图集贴图路径无效')
        path = folder / filename
        if not path.exists():
            path.write_bytes(get('https://cf-static.shinycolors.moe/' + remote.rstrip('/') + '/' + filename, binary=True))
            progress('下载贴图：' + identity + '/' + filename)
    data = json.loads((folder / 'data.json').read_text('utf-8'))
    if not data.get('skeleton', {}).get('spine', '').startswith('3.6'):
        raise ValueError('当前演出器要求 Spine 3.6 数据')
    return next(x for x in outfits() if x['id'] == identity)


SCRIPT_KINDS = {'character_event': 'produce_events', 'season_event': 'produce_events', 'unit_event': 'produce_events', 'concert_event': 'produce_events', 'communication_morning': 'produce_communications', 'birthday_event': 'special_communications', 'seasonal_event': 'special_communications', 'special_communication': 'special_communications'}


def walk_commands(obj):
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from walk_commands(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from walk_commands(v)


def sync_references(character_ids=None, target_seconds=35, progress=print):
    """Download individual original voice tracks, never use BGM-mixed video as a reference."""
    report = []
    for c in characters():
        if character_ids and c['id'] not in character_ids:
            continue
        folder = LIBRARY / 'voices' / c['id']
        folder.mkdir(parents=True, exist_ok=True)
        manifest = read_json(folder / 'manifest.json', [])
        seconds = sum(x.get('seconds', 0) for x in manifest)
        try:
            if seconds >= target_seconds:
                continue
            album = get(f'https://cf-static.shinycolors.moe/albums/album/{c["idolId"]:02d}.json') if c['id'] != 'hazuki' else {'communications': [{'communicationCategory': 'character_event', 'communicationId': '100100101'}]}
            for entry in album.get('communications', [])[:60]:
                kind = SCRIPT_KINDS.get(entry.get('communicationCategory'))
                if not kind:
                    continue
                script_id = str(entry.get('communicationId', ''))
                if not re.fullmatch(r'\d{8,}', script_id):
                    continue
                script_url = f'https://viewer.shinycolors.moe/json/{kind}/{script_id}.json'
                try:
                    script = get(script_url)
                except Exception:
                    continue
                atomic_json(WORK / 'reference-scripts' / (script_id + '.json'), script)
                for command in walk_commands(script):
                    speaker = command.get('speaker') or command.get('name')
                    voice = command.get('voice') or command.get('voiceId')
                    text = command.get('text') or command.get('message') or ''
                    if speaker not in [c['short'], c['name'], *c['speakers']] or not voice or not isinstance(text, str) or not 12 <= len(text) <= 120:
                        continue
                    voice = str(voice)
                    if not re.fullmatch(r'[a-zA-Z0-9_/-]+', voice) or any(x.get('voiceId') == voice for x in manifest):
                        continue
                    name = hashlib.sha256(voice.encode()).hexdigest()[:16]
                    raw = folder / (name + '.m4a')
                    try:
                        voice_url = 'https://viewer.shinycolors.moe/sounds/voice/events/' + voice + '.m4a'
                        raw.write_bytes(get(voice_url, binary=True))
                        wav = folder / (name + '.wav')
                        run(['ffmpeg', '-y', '-v', 'error', '-i', str(raw), '-ar', '48000', '-ac', '1', str(wav)], capture_output=True)
                        duration = probe_audio(wav)
                        if not 2 <= duration <= 15:
                            wav.unlink(missing_ok=True)
                            continue
                        manifest.append({'file': wav.name, 'voiceId': voice, 'text': text, 'speaker': speaker, 'seconds': duration, 'sourceUrl': script_url, 'audioUrl': voice_url})
                        seconds += duration
                        atomic_json(folder / 'manifest.json', manifest)
                        progress(f'角色参考：{c["nameZh"]} · {seconds:.1f} 秒')
                    except Exception:
                        pass
                    if seconds >= target_seconds:
                        break
                if seconds >= target_seconds:
                    break
            report.append({'character': c['id'], 'seconds': seconds, 'ready': seconds >= 30})
        except Exception as exc:
            report.append({'character': c['id'], 'error': str(exc), 'seconds': seconds})
            progress(c['nameZh'] + ' 参考同步未完成：' + str(exc)[:160])
        atomic_json(WORK / 'reference-sync-report.json', report)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('kind', choices=['backgrounds', 'outfits', 'outfit', 'references', 'sounds'])
    parser.add_argument('--limit', type=int, default=36)
    parser.add_argument('--id')
    parser.add_argument('--seconds', type=int, default=35)
    args = parser.parse_args()
    if args.kind == 'backgrounds': sync_backgrounds(args.limit)
    elif args.kind == 'outfits': sync_outfit_index()
    elif args.kind == 'outfit': download_outfit(args.id)
    elif args.kind == 'sounds': sync_sounds([args.id] if args.id else None)
    else: sync_references([args.id] if args.id else None, args.seconds)
