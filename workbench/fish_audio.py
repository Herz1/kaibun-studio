"""Fish's free model only. Load credentials into server memory only."""
from __future__ import annotations
import hashlib
import os
import re
import shlex
import threading
import time
from datetime import datetime, date, timezone, timedelta
from pathlib import Path
from core import ROOT, SOURCE, LIBRARY, WORK, read_json, characters, run

FISH_MODEL = 's2.1-pro-free'
FISH_URL = 'https://api.fish.audio/v1/tts'
# 2026-12-08 用户确认：请求头仍写 s2.1-pro-free，由 Fish 自动路由到 s3-pro-free；官方 S3 公告写明免费到 2026-12-31，可能续期。
FREE_OFFER_SOURCE = 'https://fish.audio/blog/fish-audio-s3-pro/'
FREE_OFFER_THROUGH = '2026-12-31'


def ensure_free_offer():
    today = datetime.now(timezone(timedelta(hours=8))).date()
    if FISH_MODEL != 's2.1-pro-free':
        raise ValueError('Fish 配音仅允许已核实的免费型号 s2.1-pro-free')
    if today > date.fromisoformat(FREE_OFFER_THROUGH):
        raise ValueError('已超过当前核实的 Fish 免费期，请先核实新的免费公告，或手动改用 Irodori／通用预听')


def api_key():
    value = os.environ.get('FISH_AUDIO_API_KEY', '').strip()
    if value:
        return value, 'environment'
    # Read only this credential; do not import the other project's entire environment.
    for path, label in [(ROOT / '.env', 'workbench/.env'), (SOURCE / '.env', 'external .env')]:
        if not path.is_file():
            continue
        for line in path.read_text('utf-8-sig').splitlines():
            match = re.match(r'^\s*(?:export\s+)?FISH_AUDIO_API_KEY\s*=\s*(.*)$', line)
            if not match:
                continue
            try:
                parts = shlex.split(match[1], comments=True)
            except ValueError:
                continue
            if parts and parts[0]:
                return parts[0], label
    raise ValueError('没有找到 Fish Audio Key，请检查环境变量或本地 .env 中的 FISH_AUDIO_API_KEY')


def voice_ids():
    try:
        import tomllib
    except ImportError:
        import tomli as tomllib
    roster = SOURCE / 'characters/characters.toml'
    records = tomllib.loads(roster.read_text('utf-8'))['characters'] if roster.is_file() else []
    records += read_json(LIBRARY / 'public_voices.json', [])
    existing = {c['id']: c['voice_id'] for c in records if re.fullmatch(r'[a-fA-F0-9]{32}', c.get('voice_id', ''))}
    local = read_json(ROOT / 'voices.local.json', {})
    return {**existing, **{role: value for role, value in local.items()
                           if isinstance(value, str) and re.fullmatch(r'[a-fA-F0-9]{32}', value)}}


def voice_cache_id(character):
    """录音缓存用的音色标识。换过声线的角色在 public_voices.json 写 cacheKey，新旧录音不会互相顶替；其余角色沿用角色 ID。"""
    return next((v['cacheKey'] for v in read_json(LIBRARY / 'public_voices.json', [])
                 if v['id'] == character and v.get('cacheKey')), character)


def line_voice(line):
    """这句该用谁的声音。旧片里换声线之前录好的句子补录时仍用旧声线；要改用新声线就显式写 voiceCharacter。"""
    who = line.get('voiceCharacter') or line['speaker']
    if line.get('voiceCharacter') or not line.get('audio'):
        return who
    entry = next((v for v in read_json(LIBRARY / 'public_voices.json', [])
                  if v['id'] == who and v.get('replaces') and v.get('since')), None)
    if entry:
        path = WORK / 'audio' / str(line['audio']).rsplit('/', 1)[-1]
        if path.is_file() and path.stat().st_mtime < datetime.fromisoformat(entry['since']).timestamp():
            return entry['replaces']
    return who


def status():
    try:
        _, origin = api_key()
        configured = True
    except ValueError:
        origin, configured = None, False
    ids = voice_ids()
    try:
        ensure_free_offer()
        active = True
    except ValueError:
        active = False
    return {'configured': configured, 'credentialSource': origin, 'model': FISH_MODEL, 'freeOfferActive': active,
            'mappedVoices': sum(c['id'] in ids for c in characters()), 'extraVoices': read_json(LIBRARY / 'public_voices.json', []), 'freeOfferThrough': FREE_OFFER_THROUGH,
            'freeOfferSource': FREE_OFFER_SOURCE, 'paidFallback': False,
            'voices': [{'character': c['id'], 'available': c['id'] in ids} for c in characters()]}


def pronunciation_dictionary(character=None):
    """外部读音表 + 角色口头禅与重音纠错词典（汉字/假名双键匹配）。"""
    try:
        import tomllib
    except ImportError:
        import tomli as tomllib
    path = SOURCE / 'characters/readings.toml'
    items = []
    if path.is_file():
        entries = tomllib.loads(path.read_text('utf-8')).get('readings', [])
        items = [{'key': e['written'], 'value': e['phonemes'], 'case_sensitive': True}
                 for e in entries if e.get('written') and e.get('phonemes')]
    try:
        from fish_pronunciation import build_pronunciation_dictionary
        return build_pronunciation_dictionary(character, items)
    except Exception:
        return [{'items': items}] if items else None


def _encode_reference_audio(ref_path):
    """将本地参考音频转为轻量 24kHz 单声道 MP3 字节流并缓存，供 msgpack references 使用。"""
    src = Path(ref_path)
    if not src.is_file():
        raise ValueError(f'参考音频不存在：{src}')
    if src.suffix.lower() == '.mp3' and src.stat().st_size <= 512 * 1024:
        return src.read_bytes()
    cache_dir = WORK / 'audio' / 'ref-cache'
    cache_dir.mkdir(parents=True, exist_ok=True)
    sig = hashlib.sha256(f'{src.resolve()}|{src.stat().st_size}|{src.stat().st_mtime_ns}'.encode()).hexdigest()[:16]
    mp3 = cache_dir / f'{src.stem}-{sig}.mp3'
    if not mp3.is_file():
        tmp = mp3.with_name(f'{mp3.stem}-{os.getpid()}-{threading.get_ident()}.tmp.mp3')  # 并发请求会同时转码同一条参考
        try:
            run(['ffmpeg', '-y', '-v', 'error', '-i', str(src), '-ac', '1', '-ar', '24000', '-b:a', '96k', str(tmp)], capture_output=True)
            os.replace(tmp, mp3)
        finally:
            tmp.unlink(missing_ok=True)
    return mp3.read_bytes()


def request_audio(text, character, prosody=None, temperature=None, top_p=None, *,
                  references=None, normalize=True, chunk_length=300, extra_pronunciations=None):
    import requests
    ensure_free_offer()
    key, _ = api_key()
    use_refs = bool(references)
    reference = None if use_refs else voice_ids().get(character)
    if not use_refs and not reference:
        raise ValueError('所选角色没有 Fish 音色映射，请选择其他音色')
    # Never read FISH_AUDIO_MODEL: that setting may select a paid model in the external configuration.
    body = {'text': text, 'format': 'wav', 'sample_rate': 44100, 'latency': 'normal',
            'chunk_length': int(chunk_length), 'normalize': bool(normalize), 'language': 'ja'}
    if use_refs:
        encoded = []
        for item in references:
            audio_bytes = item['audio'] if isinstance(item.get('audio'), (bytes, bytearray)) else _encode_reference_audio(item['path'])
            encoded.append({'audio': bytes(audio_bytes), 'text': str(item.get('text', ''))})
        body['references'] = encoded
    else:
        body['reference_id'] = reference
    if prosody:
        body['prosody'] = prosody
    for name, value, upper in [('temperature', temperature, 1.2), ('top_p', top_p, 1.0)]:
        if value is not None:
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                raise ValueError(f'{name} 必须在 0.1–{upper} 之间') from None
            if isinstance(value, bool) or not 0.1 <= number <= upper:
                raise ValueError(f'{name} 必须在 0.1–{upper} 之间')
            body[name] = number
    dictionary = pronunciation_dictionary(character)
    if extra_pronunciations:
        base_items = list(dictionary[0]['items']) if dictionary else []
        existing = {x['key']: i for i, x in enumerate(base_items)}
        for k, v in extra_pronunciations.items():
            entry = {'key': k, 'value': v, 'case_sensitive': True}
            if k in existing:
                base_items[existing[k]] = entry
            else:
                base_items.insert(0, entry)
        dictionary = [{'items': base_items}]
    if dictionary:
        body['pronunciation_dictionary'] = dictionary
    if use_refs:
        import msgpack
        headers = {'Authorization': ' '.join(('Bearer', key)), 'model': FISH_MODEL, 'Content-Type': 'application/msgpack'}
        req_kwargs = {'data': msgpack.packb(body)}
    else:
        headers = {'Authorization': ' '.join(('Bearer', key)), 'model': FISH_MODEL, 'Content-Type': 'application/json'}
        req_kwargs = {'json': body}
    for attempt in range(3):
        try:
            response = requests.post(FISH_URL, headers=headers, timeout=(15, 180), **req_kwargs)
        except requests.RequestException:
            if attempt < 2:
                time.sleep(2 ** (attempt + 1))
                continue
            raise ValueError('暂时无法连接 Fish Audio，请稍后重试') from None
        if response.status_code in (429, 503) and attempt < 2:
            time.sleep(2 ** (attempt + 1))
            continue
        if not response.ok:
            message = response.text[:350].replace(key, '[REDACTED]')
            explanation = {401: 'Key 无效或已失效', 402: '免费模型暂不可用', 404: '免费模型或音色不存在', 429: '请求达到限流', 503: '免费服务暂不可用'}.get(response.status_code, '合成失败')
            raise ValueError(f'Fish Audio {explanation}（HTTP {response.status_code}）：{message}。可手动改用 Irodori 或通用预听。')
        if not response.content or 'json' in response.headers.get('Content-Type', ''):
            raise ValueError('Fish Audio 没有返回有效音频')
        return response.content
    raise ValueError('Fish Audio 暂不可用，请稍后重试')
