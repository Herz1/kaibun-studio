"""Inventory and audition local original-game voice references."""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import math
import os
import re
import sys
import time
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import uuid4

import core
from canon_lines import character, filter_stories, parse_index
from sync_assets import SCRIPT_KINDS, walk_commands

VIEWER = 'https://viewer.shinycolors.moe'
SAMPLE_RATE = 24000
BUCKETS = ('irritated', 'sharp', 'panic', 'sob', 'soft')
BUCKET_LABELS = ('日常不耐烦', '嘴硬毒舌', '恐慌嘶吼', '崩溃哭腔', '低语软化')
VOICE_ID = re.compile(r'[\w-]+(?:/[\w-]+)*\Z', re.ASCII)
STORY_PATH = re.compile(r'[a-z_]+/\d+(?:/\d+)*\.json\Z')
KEYWORDS = {
    'irritated': r'チッ|ちっ|めんど|面倒|もういい|だから|なんだよ|勝手|どけ',
    'sharp': r'うるせ|うるさ|ふざけ|バカ|ばか|クソ|じゃね|だろ|オマエ|アンタ|食ってろ',
    'panic': r'やめ[ろて]|近づくな|触るな|来るな|いやだ|嫌だ|助け|怖[いっ]|何で|なんで|はぁっ',
    'sob': r'ごめん|泣|涙|ひっく|ぐす|うぅ|つらい|苦し|悪い|許して|お願い',
    'soft': r'ありがとう|ありがと|ごめん|よかった|大丈夫|平気|お疲れ|だけだ|そばに',
}


def folder(identity):
    return core.WORK / 'voice-refs' / core.safe_id(identity)


def clip_name(voice_id, suffix):
    return hashlib.sha256(voice_id.encode()).hexdigest()[:24] + suffix


def relative(path):
    return path.relative_to(core.ROOT).as_posix()


def story_urls(who, local):
    index_path = core.LIBRARY / 'canon/story-index.json'
    album_path = core.WORK / 'character-memory-research' / ('album-' + who['id'] + '.json')
    index, album = core.read_json(index_path), core.read_json(album_path)
    paths = set()
    if index is not None and who['idolId'] is not None:
        paths.update(s['path'] for s in filter_stories(parse_index(index), who['idolId']))
    categories = {**SCRIPT_KINDS, 'communication_cheer': 'produce_communication_cheers',
                  'communication_audition': 'produce_communication_auditions',
                  'communication_television': 'produce_communication_televisions'}
    for entry in (album or {}).get('communications', []):
        kind = categories.get(entry.get('communicationCategory'))
        if kind:
            for field in ('communicationId', 'successCommunicationId', 'failureCommunicationId'):
                sid = str(entry.get(field) or '')
                if sid.isdecimal() and len(sid) >= 8:
                    paths.add(f'{kind}/{sid}.json')
    return {
        'indexes': [relative(p) for p in (index_path, album_path) if p.is_file()],
        'missingStoryUrls': [f'{VIEWER}/json/{p}' for p in sorted(paths - local)
                             if STORY_PATH.fullmatch(p)],
    }


def scan(identity):
    who = character(identity)
    identity = who['id']
    aliases = {who['short'], who['name'], *who['speakers']}
    base = core.LIBRARY / 'game-bg/scripts'
    official = core.LIBRARY / 'voices' / identity
    memory = core.LIBRARY / 'character-memory' / identity
    cache = core.WORK / 'character-memory-research'
    rows, local, primary_ids, warnings = {}, set(), set(), []

    def add(voice_id, text, speaker, path, story=None, audio=None, *, primary=False):
        if (speaker not in aliases or not isinstance(voice_id, str) or not VOICE_ID.fullmatch(voice_id)
                or not isinstance(text, str) or not text.strip()):
            return
        if primary:
            primary_ids.add(voice_id)
        row = rows.setdefault(voice_id, {
            'voiceId': voice_id, 'text': text, 'speaker': speaker, 'sourceFile': relative(path),
            'sourceUrl': VIEWER + '/json/' + story if story else None,
            'audioUrl': f'{VIEWER}/sounds/voice/events/{voice_id}.m4a',
            'wav': 'clips/' + clip_name(voice_id, '.wav'),
        })
        if audio and audio.is_file():
            row.setdefault('localAudio', relative(audio))
        if story:
            local.add(story)

    def read_script(path, story=None, primary=False):
        try:
            commands = list(walk_commands(core.read_json(path)))
        except ValueError as exc:
            warnings.append(f'{relative(path)}: {exc}')
            return
        if story:
            local.add(story)
        for command in commands:
            voice_id = command.get('voice') or command.get('voiceId')
            if not isinstance(voice_id, str):
                continue
            # Old reference-scripts caches use only the numeric story name.
            from_voice = voice_id.rpartition('/')[0] + '.json'
            inferred = (from_voice if STORY_PATH.fullmatch(from_voice)
                        and from_voice.rsplit('/', 1)[-1] == path.name else None)
            add(voice_id, command.get('text') or command.get('message'),
                command.get('speaker') or command.get('name'), path, story or inferred, primary=primary)

    primary_files = sorted(base.rglob('*.json'))
    for path in primary_files:
        read_script(path, path.relative_to(base).as_posix(), primary=True)
    for path in sorted(cache.glob('script-*.json')):
        match = re.fullmatch(r'script-([a-z_]+)-(\d+)\.json', path.name)
        if match:
            read_script(path, f'{match[1]}/{match[2]}.json')
    for path in sorted((core.WORK / 'reference-scripts').glob('*.json')):
        read_script(path)

    manifest = official / 'manifest.json'
    measured = memory / 'measured.json'
    for path, items in ((manifest, core.read_json(manifest, [])),
                        (measured, core.read_json(measured, {}).get('samples', []))):
        for item in items:
            if path == measured and (item.get('voiceOwnership') or {}).get('status') != 'verified-original-speaker-and-text':
                continue
            url = item.get('sourceUrl') or ''
            story = url.removeprefix(VIEWER + '/json/')
            audio = None
            if item.get('file'):
                base_audio = official if path == manifest else memory / 'audio'
                audio = core.contained(base_audio, item['file'])
                if path == measured and not audio.is_file():
                    original = official / audio.name
                    audio = original if original.is_file() else None
            add(item.get('voiceId'), item.get('text'), item.get('speaker'), path,
                story if STORY_PATH.fullmatch(story) else None, audio)

    root = folder(identity)
    for row in rows.values():
        # Reuse original M4As from interrupted fetches, including those whose
        # conversion has not yet completed.
        raw = root / 'downloads' / clip_name(row['voiceId'], '.m4a')
        row['availableLocally'] = bool(row.get('localAudio') or raw.is_file() or (root / row['wav']).is_file())
    candidates = sorted(rows.values(), key=lambda row: row['voiceId'])
    existing = sum(row['availableLocally'] for row in candidates)
    result = {
        'version': 1, 'character': identity, 'gameScripts': len(primary_files),
        'gameScriptCandidates': len(primary_ids), 'candidates': candidates,
        'counts': {'total': len(rows), 'local': existing, 'needsDownload': len(rows) - existing},
        'warnings': warnings, **story_urls(who, local),
    }
    core.atomic_json(root / 'candidates.json', result)
    return result


@contextmanager
def exclusive(path):
    """Hold a one-byte advisory lock; process exit releases it after a crash."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as stream:
        stream.seek(0)
        if os.name == 'nt':
            import msvcrt
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise RuntimeError(f'另一个任务正使用 {path.name}') from None
        else:
            import fcntl
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError(f'另一个任务正使用 {path.name}') from None
        yield


class FetchStopped(RuntimeError):
    pass


class Downloader:
    def __init__(self, state, request=None, clock=time.time, sleep=time.sleep):
        self.state, self.clock, self.sleep = state, clock, sleep
        self.session = None
        if request is None:
            import requests
            self.session = requests.Session()
            self.session.headers['User-Agent'] = 'Kaibun-Studio-voice-refs/1.0 (serial; interval >= 1.1s)'
            self.session.mount('https://', requests.adapters.HTTPAdapter(
                pool_connections=1, pool_maxsize=1, max_retries=0, pool_block=True))
            request = lambda url: self.session.get(url, timeout=(15, 60), allow_redirects=False)
        self.request = request

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.session:
            self.session.close()

    def get(self, url):
        import requests
        last = core.read_json(self.state, {}).get('at')
        if last is not None:
            delay = max(0, 1.1 - max(0, self.clock() - last))
            if delay:
                self.sleep(delay)
        core.atomic_json(self.state, {'at': self.clock()})
        try:
            response = self.request(url)
        except requests.RequestException as exc:
            raise FetchStopped(f'{type(exc).__name__}，停止下载：{url}') from None
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise FetchStopped(f'HTTP {response.status_code}，立即停止：{url}')
        if len(response.content) < 12 or response.content[4:8] != b'ftyp':
            raise FetchStopped(f'响应不是 M4A，停止下载：{url}')
        return response.content


def candidate_document(root):
    data = core.read_json(root / 'candidates.json')
    if data is None:
        raise ValueError('请先运行 scan')
    return data


def fetch(identity, limit=None, *, local_only=False, downloader=None):
    if limit is not None and limit < 1:
        raise ValueError('--limit 必须为正整数')
    root = folder(identity)
    results = dict(converted=0, downloaded=0, skipped=0, missing=0, pending=0)
    rows = candidate_document(root)['candidates']
    with exclusive(root.parent / 'fetch.lock'):
        state = root / 'downloads.json'
        acquired = core.read_json(state, {})
        if local_only or downloader is not None:
            from contextlib import nullcontext
            client = nullcontext(downloader)
        else:
            client = Downloader(root.parent / 'request-state.json')
        with client as remote:
            for row in rows:
                voice_id = row['voiceId']
                if not VOICE_ID.fullmatch(voice_id):
                    raise ValueError(f'无效 voiceId: {voice_id}')
                target = core.contained(root / 'clips', clip_name(voice_id, '.wav'))
                if target.is_file():
                    results['skipped'] += 1
                    continue
                raw = root / 'downloads' / clip_name(voice_id, '.m4a')
                source = core.contained(core.ROOT, row['localAudio']) if row.get('localAudio') else raw
                source = source if source.is_file() else raw
                if not source.is_file():
                    if remote is None or limit is not None and results['downloaded'] + results['missing'] >= limit:
                        results['pending'] += 1
                        continue
                    url = f'{VIEWER}/sounds/voice/events/{voice_id}.m4a'
                    if acquired.get(voice_id, {}).get('status') == 404:
                        results['skipped'] += 1
                        continue
                    data = remote.get(url)
                    acquired[voice_id] = {'url': url, 'status': 200 if data is not None else 404,
                                          'at': datetime.now(timezone.utc).isoformat()}
                    if data is None:
                        core.atomic_json(state, acquired)
                        results['missing'] += 1
                        continue
                    publish_bytes(raw, data)
                    core.atomic_json(state, acquired)
                    results['downloaded'] += 1
                target.parent.mkdir(parents=True, exist_ok=True)
                temp = target.with_name(f'{target.stem}.{uuid4().hex}.tmp.wav')
                try:
                    core.run(['ffmpeg', '-y', '-v', 'error', '-i', str(source), '-ar', str(SAMPLE_RATE),
                              '-ac', '1', '-c:a', 'pcm_s16le', str(temp)], capture_output=True)
                    os.replace(temp, target)
                finally:
                    temp.unlink(missing_ok=True)
                results['converted'] += 1
    return results


def publish_bytes(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f'{path.name}.{uuid4().hex}.tmp')
    try:
        temp.write_bytes(content)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def wav_stats(path):
    import librosa
    import numpy as np
    import soundfile as sf

    y, sr = sf.read(path, dtype='float32')
    if y.ndim != 1 or not len(y) or not np.isfinite(y).all():
        raise ValueError(f'需要非空单声道 PCM: {path.name}')
    seconds = len(y) / sr
    frame = 1024 if sr <= 24000 else 2048
    hop = frame // 4
    f0, voiced, _ = librosa.pyin(y, fmin=75, fmax=750, sr=sr, frame_length=frame, hop_length=hop)
    rms_frames = librosa.feature.rms(y=y, frame_length=frame, hop_length=hop)[0]
    rms = float(np.sqrt(np.mean(y ** 2)))
    voiced = voiced & np.isfinite(f0) & (rms_frames >= max(10 ** (-55 / 20), rms / 12))
    pitch = f0[voiced]
    return {'seconds': seconds, 'voicedRatio': float(np.mean(voiced)), 'rms': rms,
            'rmsDbfs': 20 * math.log10(max(rms, 1e-9)), 'peak': float(np.max(np.abs(y))),
            'clippingRatio': float(np.mean(np.abs(y) >= .999)),
            'pitchMedianHz': float(np.median(pitch)) if len(pitch) else None,
            'pitchVarianceHz2': float(np.var(pitch)) if len(pitch) else None}


def japanese_characters(text):
    text = unicodedata.normalize('NFKC', text).replace('ー', '')
    return sum(unicodedata.name(char, '').startswith(
        ('HIRAGANA LETTER', 'KATAKANA LETTER', 'CJK UNIFIED IDEOGRAPH', 'CJK COMPATIBILITY IDEOGRAPH'))
        or char in '々〆ゝゞヽヾ' for char in text)


def assess(text, metrics):
    seconds = metrics['seconds']
    count = japanese_characters(text)
    rate = count / seconds
    issues = []
    if rate < 2:
        issues.append('text-rate')
    if not 2 <= seconds <= 12:
        issues.append('duration')
    if metrics['voicedRatio'] < .45:
        issues.append('voiced-ratio')
    return {**metrics, 'characters': count, 'charsPerSecond': rate,
            'eligible': not issues, 'excludedBy': issues}


def score(identity):
    root = folder(identity)
    candidates = candidate_document(root)['candidates']
    path = root / 'scores.json'
    previous = {row['voiceId']: row for row in core.read_json(path, {}).get('entries', [])}
    entries = []
    for row in candidates:
        wav = core.contained(root, row['wav'])
        if not wav.is_file():
            continue
        sha = hashlib.sha256(wav.read_bytes()).hexdigest()
        old = previous.get(row['voiceId'], {})
        metrics = old.get('metrics')
        if not metrics or old.get('sha256') != sha or old.get('text') != row['text']:
            metrics = assess(row['text'], wav_stats(wav))
        entries.append({**row, 'sha256': sha, 'metrics': metrics})
    result = {'version': 1, 'character': identity, 'entries': entries}
    core.atomic_json(path, result)
    return result


def suggest(text, m):
    text = unicodedata.normalize('NFKC', text)
    emph = min(3, text.count('!'))
    questions = min(2, text.count('?'))
    pause = min(3, len(re.findall(r'…+|\.{3,}|─{2,}', text)))
    loud = max(-2, min(2, (m['rmsDbfs'] + 24) / 6))
    pitch = min(2.5, math.sqrt(m['pitchVarianceHz2'] or 0) / 32)
    speed = max(-2, min(2, (m['charsPerSecond'] - 4) / 2))
    cues = {name: min(3, len(re.findall(pattern, text, re.IGNORECASE))) for name, pattern in KEYWORDS.items()}
    raw = {
        'irritated': 4 + 2.4 * cues['irritated'] + .5 * questions + .5 * speed - .35 * emph - .4 * pitch,
        'sharp': 3 + 2.8 * cues['sharp'] + .6 * emph + .5 * loud + .65 * speed,
        'panic': 2 + 2.8 * cues['panic'] + 1.15 * emph + .65 * questions + .85 * loud + pitch + .55 * speed,
        'sob': 2 + 3.2 * cues['sob'] + .85 * pause + .4 * emph + 1.15 * pitch - .75 * speed,
        'soft': 4 + 2.6 * cues['soft'] + .55 * pause - .9 * loud - .65 * pitch - .75 * speed - .85 * emph,
    }
    return {name: round(max(0, value), 3) for name, value in raw.items()}


def bucket(identity):
    root = folder(identity)
    scored = core.read_json(root / 'scores.json')
    if scored is None:
        raise ValueError('请先运行 score')
    entries = [{**row, 'scores': suggest(row['text'], row['metrics'])}
               for row in scored['entries'] if row['metrics']['eligible']]
    result = {'version': 1, 'character': identity, 'kind': 'suggested', 'buckets': {
        name: sorted(entries, key=lambda row: (-row['scores'][name], row['voiceId']))[:8]
        for name in BUCKETS}}
    core.atomic_json(root / 'buckets.json', result)
    return result


def sheet(identity):
    root = folder(identity)
    data = core.read_json(root / 'buckets.json')
    if data is None:
        raise ValueError('请先运行 bucket')
    sections = []
    for name, label in zip(BUCKETS, BUCKET_LABELS):
        clips = []
        for row in data['buckets'][name]:
            metrics = ' · '.join(f'{k} {v:.3f}' if isinstance(v, float) else f'{k} {v}'
                                 for k, v in row['metrics'].items() if k not in ('eligible', 'excludedBy'))
            scores = ' · '.join(f'{k} {v:.2f}' for k, v in row['scores'].items())
            clips.append(f'<article><p lang="ja">{html.escape(row["text"])}</p>'
                         f'<audio controls preload="none" src="{html.escape(row["wav"], quote=True)}"></audio>'
                         f'<p><code>{html.escape(row["voiceId"])}</code></p>'
                         f'<p>{html.escape(scores)}</p><p>{html.escape(metrics)}</p></article>')
        sections.append(f'<section><h2>{name} · {label}</h2>{"".join(clips) or "<p>暂无合格候选</p>"}</section>')
    body = ''.join(sections)
    page = f"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>路加原声试听</title><style>
:root {{ color-scheme: light dark; font: 15px/1.5 system-ui, sans-serif }}
body {{ margin: 1.25rem }} main {{ display:grid; grid-template-columns:repeat(5,minmax(15rem,1fr)); gap:1rem; overflow:auto }}
article {{ border-block-start:1px solid GrayText; padding:.4rem 0; overflow-wrap:anywhere }}
audio {{ width:100% }} h2 {{ font-size:1rem }} article p {{ white-space:pre-line }}
</style><h1>路加原声试听</h1><p>规则建议。试听后按优先顺序把 voiceId 写入 buckets.final.json。</p>
<main>{body}</main></html>"""
    path = root / 'listen.html'
    publish_bytes(path, page.encode('utf-8'))
    return path


def positive(value):
    return core.safe_id(value) and _positive_int(value)


def _positive_int(value):
    result = int(value)
    if result < 1:
        raise argparse.ArgumentTypeError('必须为正整数')
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    for action in ('scan', 'fetch', 'score', 'bucket', 'sheet'):
        command = commands.add_parser(action)
        command.add_argument('--character', default='luca')
        if action == 'fetch':
            command.add_argument('--limit', type=_positive_int, help='本次最多请求数；本地转换不计入')
            command.add_argument('--local-only', action='store_true', help='只转换已存在的原声')
    args = parser.parse_args(argv)
    try:
        identity = character(args.character)['id']
        if args.action == 'scan':
            data = scan(identity)
            result = {**data['counts'], 'gameScripts': data['gameScripts'],
                      'gameScriptCandidates': data['gameScriptCandidates'],
                      'missingStoryUrls': len(data['missingStoryUrls']), 'indexes': data['indexes'],
                      'warnings': data['warnings']}
        elif args.action == 'fetch':
            result = fetch(identity, args.limit, local_only=args.local_only)
        elif args.action == 'score':
            rows = score(identity)['entries']
            result = {'scored': len(rows), 'eligible': sum(row['metrics']['eligible'] for row in rows)}
        elif args.action == 'bucket':
            result = {name: len(rows) for name, rows in bucket(identity)['buckets'].items()}
        else:
            result = {'sheet': str(sheet(identity))}
    except (OSError, ValueError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
