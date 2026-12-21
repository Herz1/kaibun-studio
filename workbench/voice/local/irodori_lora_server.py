"""Serve installed Irodori LoRA voices and traditional speaker references."""
from __future__ import annotations

import argparse
import base64
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
import math
import os
from threading import Lock

import torch
from fastapi import Depends, FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel

from import_irodori_lora_pack import PACKS, ROOT, SOURCE, build_registry, inside, read_json, scan_packs, write_registry
from irodori_lora_engine import CHECKPOINT, FastIrodoriLoraEngine
from irodori_openai_tts import app as legacy
from irodori_openai_tts.audio import CONTENT_TYPES, encode_audio, normalize_response_format
from irodori_openai_tts.voices import NO_REF_IDS, VoiceRegistry, VoiceSpec

LEGACY_VOICES = ROOT / 'library' / 'voices'
MODEL_SOURCE = 'Aratako/Irodori-TTS-v4-Large-Quantized/int4-weight-only'
REFERENCE_FIELDS = ('ref_wav', 'ref_wavs', 'ref_latent', 'ref_latents', 'ref_embed', 'no_ref')
VOICE_DEFAULTS = {'caption': '', 'num_steps': 24, 'cfg_scale_text': 2.9, 'cfg_scale_speaker': 3.5, 'deess': 0.25}

# 内置零参考 NPC / 路人 / 职员声线预设（使用 Irodori v4-Large 原生 caption 驱动，0 云端成本）
NPC_CAPTION_PRESETS = {
    'mob_male': {'caption': '自然な20代の日本人男性の声。日常会話の落ち着いた口調で明瞭に話す。', 'cfg_scale_speaker': 3.0, 'aliases': ('路人男', '男路人', '男子路人', '路人甲')},
    'mob_female': {'caption': '自然な20代の日本人女性の声。親しみやすく明瞭な日常会話の口調で話す。', 'cfg_scale_speaker': 3.0, 'aliases': ('路人女', '女路人', '女子路人', '路人乙')},
    'staff_male': {'caption': 'てきぱきと話す20代後半の男性スタッフの声。明瞭で実務的な口調。', 'cfg_scale_speaker': 3.0, 'aliases': ('男工作人员', '工作人员男', '工作人员', '导播', '摄影师', '场务')},
    'staff_female': {'caption': '丁寧で明るい20代の女性スタッフの声。スタジオ現場の気配りのある口調で話す。', 'cfg_scale_speaker': 3.0, 'aliases': ('女工作人员', '工作人员女', '化妆师', '助理', '女助理')},
    'reporter': {'caption': 'はきはきと話す20代後半の女性記者の声。インタビュー向けの明瞭で少し興奮した口調。', 'cfg_scale_speaker': 3.0, 'aliases': ('记者', '采访记者', '女记者', '娱乐记者')},
    'fan_male': {'caption': '元気で熱量のある20代の男性ファンの声。嬉しそうに弾んだ口調で話す。', 'cfg_scale_speaker': 3.0, 'aliases': ('男粉丝', '粉丝男', '男观众', '观众男')},
    'fan_female': {'caption': '明るく楽しそうな10代後半から20代前半の女性ファンの声。ワクワクした口調で話す。', 'cfg_scale_speaker': 3.0, 'aliases': ('女粉丝', '粉丝女', '女观众', '观众女')},
    'shopkeeper': {'caption': '穏やかで気さくな40代男性の店主の声。温かみのある落ち着いた口調で話す。', 'cfg_scale_speaker': 3.0, 'aliases': ('店主', '老板', '店员', '咖啡店老板')},
    'narrator': {'caption': '落ち着いた明瞭な女性のナレーション声。穏やかで聴き取りやすく丁寧に話す。', 'cfg_scale_speaker': 3.0, 'aliases': ('旁白', 'ナレーション')},
    'anchor': {'caption': 'プロフェッショナルな30代女性アナウンサーの声。ニュース報道向けに正確で明瞭に話す。', 'cfg_scale_speaker': 3.0, 'aliases': ('主播', '电视主播', 'アナウンサー')},
    'nurse': {'caption': '優しく丁寧な30代女性の看護師の声。安心感のある柔らかな口調で話す。', 'cfg_scale_speaker': 3.0, 'aliases': ('护士', '看護師')},
    'believer': {'caption': '低く落ち着いた30代女性の声。静かで少し張り詰めた口調でゆっくり話す。', 'cfg_scale_speaker': 3.0, 'aliases': ('信徒', '过激粉丝')},
}

# 多参考零样本角色（其余 17 位偶像 + 叶月 + 制作人 + 社长）的情绪导词自动映射
MULTIREF_EMOTION_DESC = {
    'happy': '明るく嬉しそうに、弾んだ声で自然に話す。',
    'excited': 'とても興奮して楽しそうに、元気いっぱいに話す。',
    'angry': '感情を強く込めて、はっきり怒って話す。',
    'surprised': '驚いて、少し息を呑みながら反応して話す。',
    'shy': '恥ずかしそうに、少し照れながら柔らかく話す。',
    'sad': '静かに悲しみを込めて、少し切なく話す。',
    'crying': '涙をこらえて悲しそうに、言葉を丁寧に区切って話す。',
    'serious': '真剣で落ち着いたトーンで、はっきり明瞭に話す。',
    'gentle': '優しく穏やかに、相手を気遣うように柔らかく話す。',
    'nervous': '少し焦って緊張気味に、早口になりかけながら話す。',
    'puzzled': '少し首をかしげるように、戸惑いながら問いかける口調で話す。',
    'tsun': '少し強がってぶっきらぼうに、でも照れを隠すように話す。',
    'calm': '落ち着いて自然に、明瞭な日本語で話す。',
}


def build_multiref_caption(character: str, emotion: str) -> str:
    emo_desc = MULTIREF_EMOTION_DESC.get(emotion, '')
    if not emo_desc:
        return ''
    if character in ('producer', 'producer-nref'):
        prefix = '落ち着いた20代後半の日本人男性の自然な声。'
    elif character == 'president':
        prefix = '威厳と温かみのある中年男性の落ち着いた声。'
    else:
        prefix = '若い日本人女性の自然で明瞭な声。'
    return prefix + emo_desc


def label(value):
    return str(value or '').strip().casefold()


def compact_name(value):
    return ''.join(c for c in label(value) if c not in ' _-')


def load_voices(pack_root, legacy_root):
    path = pack_root / 'registry.json'
    registry = read_json(path) if path.is_file() else build_registry(pack_root)
    native = VoiceRegistry(legacy.settings.model_copy(update={
        'voices_dir': legacy_root, 'voice_aliases_file': None}))
    fallback = {spec.voice_id: spec for spec in native.list()}
    if legacy_root.is_dir():
        for directory in sorted(legacy_root.iterdir()):
            if directory.is_dir() and directory.name not in fallback:
                refs = tuple(str(p) for p in sorted(directory.glob('*.wav')))
                if refs:
                    fallback[directory.name] = VoiceSpec(directory.name, ref_wavs=refs[:5])
    for npc_id in NPC_CAPTION_PRESETS:
        if npc_id not in fallback:
            fallback[npc_id] = VoiceSpec(npc_id, no_ref=True)
    aliases = {compact_name(alias): cid for alias, cid in registry['character_aliases'].items()}
    aliases.update({compact_name(cid): cid for cid in registry['characters'].keys() | fallback.keys()})
    for npc_id, cfg in NPC_CAPTION_PRESETS.items():
        for alias in cfg.get('aliases', ()):
            aliases.setdefault(compact_name(alias), npc_id)
    for alias, cid in (
        ('社长', 'president'), ('社長', 'president'), ('天井努', 'president'),
        ('制作人', 'producer-nref'), ('製作人', 'producer-nref'), ('叶月', 'hazuki'), ('七草叶月', 'hazuki'),
        ('恋钟', 'kogane'), ('摩美美', 'mamimi'), ('咲耶', 'sakuya'), ('结华', 'yuika'), ('雾子', 'kiriko'),
        ('果穗', 'kaho'), ('智代子', 'chiyoko'), ('树里', 'juri'), ('凛世', 'rinze'), ('夏叶', 'natsuha'),
        ('透', 'toru'), ('圆香', 'madoka'), ('小糸', 'koito'), ('雏菜', 'hinana'),
        ('路加', 'luca'), ('羽那', 'hana'), ('阳希', 'haruki'), ('春希', 'haruki'),
    ):
        aliases.setdefault(compact_name(alias), cid)
    return registry, fallback, aliases


def option(payload, key, default=None):
    values = payload.irodori.model_dump(exclude_unset=True)
    return values.get(key, (payload.model_extra or {}).get(key, default))


def resolve_voice(payload, snapshot, pack_root, legacy_root):
    registry, fallback, aliases = snapshot
    requested = str(VoiceRegistry._voice_id_from_request(payload.voice) or legacy.settings.default_voice
                    or ('mano' if 'mano' in registry['characters'] or 'mano' in fallback else 'none')).strip()
    character = aliases.get(compact_name(requested), requested)
    characters, voices = registry['characters'], registry['voices']
    selected = requested if requested in voices else None
    # Packs also contain bare role IDs. Preserve their exact preset for plain
    # requests and treat the bare role as a routing selector when given a mood.
    if character in characters and (selected is None or selected == character):
        mood_map = registry['emotion_voice_map'].get(character, {})
        persona_lbl = label(option(payload, 'persona'))
        emotion_lbl = label(option(payload, 'emotion'))
        probes = []
        if persona_lbl and emotion_lbl:
            probes.append(f'{persona_lbl}_{emotion_lbl}')
            if persona_lbl in ('business', 'front', 'public'):
                probes.append(f'omote_{emotion_lbl}')
        probes.extend((persona_lbl, emotion_lbl))
        for mood in probes:
            match = mood_map.get(mood) if mood else None
            if match:
                selected = match
                break
        else:
            selected = selected or characters[character]['default_voice']
    if selected is not None:
        detail = voices[selected]
        adapter = inside(pack_root, detail['lora_dir'])
        spec = VoiceSpec(selected, ref_wavs=tuple(str(inside(pack_root, p)) for p in detail['ref_wavs']) or None,
                         no_ref=detail['no_ref'])
        defaults = {key: detail.get(key, value) for key, value in VOICE_DEFAULTS.items()}
    else:
        adapter, defaults = None, dict(VOICE_DEFAULTS)
        spec = fallback.get(requested) or fallback.get(character)
        if spec is None and label(requested) in NO_REF_IDS and legacy.settings.allow_no_ref_voice:
            spec = VoiceSpec(label(requested), no_ref=True)
        if spec is not None:
            emotion_lbl = label(option(payload, 'emotion'))
            if spec.voice_id in NPC_CAPTION_PRESETS:
                npc_cfg = NPC_CAPTION_PRESETS[spec.voice_id]
                base_cap = npc_cfg['caption']
                emo_extra = MULTIREF_EMOTION_DESC.get(emotion_lbl, '') if emotion_lbl and emotion_lbl != 'calm' else ''
                defaults['caption'] = (base_cap + emo_extra) if emo_extra else base_cap
                defaults['cfg_scale_speaker'] = npc_cfg.get('cfg_scale_speaker', 3.0)
            elif not spec.no_ref and emotion_lbl:
                auto_cap = build_multiref_caption(spec.voice_id, emotion_lbl)
                if auto_cap:
                    defaults['caption'] = auto_cap

    explicit = {key: option(payload, key) for key in REFERENCE_FIELDS}
    hands_off = adapter is not None and option(payload, 'use_voice_defaults', False)
    if not hands_off and (any(explicit[field] is not None for field in REFERENCE_FIELDS[:-1]) or explicit['no_ref']):
        for key in ('ref_wavs', 'ref_latents'):
            explicit[key] = legacy._as_reference_paths(explicit[key], key)
        for key in REFERENCE_FIELDS[:-1]:
            value = explicit[key]
            if value is not None:
                if isinstance(value, tuple):
                    explicit[key] = tuple(str((legacy_root / p).resolve()) for p in value)
                elif isinstance(value, str):
                    explicit[key] = str((legacy_root / value).resolve())
                else:
                    raise ValueError(f'{key} must be a path')
        spec = VoiceSpec(spec.voice_id if spec else 'request', **explicit)
    if spec is None:
        raise ValueError(f'Unknown Irodori voice: {requested}')
    return spec, adapter, defaults


class ReloadRequest(BaseModel):
    reimport: bool = False


def create_app(engine=None, *, pack_root=PACKS, legacy_root=LEGACY_VOICES, preload=True, import_source=SOURCE):
    engine = FastIrodoriLoraEngine() if engine is None else engine
    gpu_lock = Lock()
    reload_lock = Lock()
    snapshot = load_voices(pack_root, legacy_root)
    loading = False

    @asynccontextmanager
    async def lifespan(_app):
        if preload:
            engine.load()
        yield

    auth = [Depends(legacy.require_auth)]
    app = FastAPI(title='Irodori INT4 LoRA', lifespan=lifespan)
    app.add_exception_handler(HTTPException, legacy.http_exception_handler)
    app.add_exception_handler(RequestValidationError, legacy.validation_exception_handler)

    def counts():
        registry, fallback, _ = snapshot
        return {'lora_characters': len(registry['characters']), 'lora_voice_ids': len(registry['voices']),
                'characters': len((registry['characters'].keys() | fallback.keys()) - {'none'}),
                'voice_ids': len(registry['voices'].keys() | fallback.keys())}

    @app.get('/health')
    def health():
        info = engine.status()
        return {'status': 'ok', 'lora_engine': True, 'emotion_routing': True,
                'model': {'id': legacy.settings.model_name, 'hf_checkpoint': MODEL_SOURCE,
                          'model_device': 'cuda', 'codec_device': 'cuda',
                          'model_precision': 'bf16', 'codec_precision': 'fp32'},
                'runtime': {'preload': preload, 'loading': loading, 'max_concurrent_synthesis': 1, **info},
                'voices': counts()}

    @app.get('/v1/models', dependencies=auth)
    def models():
        return {'object': 'list', 'data': [{'id': legacy.settings.model_name, 'object': 'model',
                                            'created': 0, 'owned_by': 'local'}]}

    @app.get('/v1/voices', dependencies=auth)
    @app.get('/v1/audio/voices', dependencies=auth)
    def list_voices():
        registry, fallback, _ = snapshot
        data = {key: {'id': key, 'object': 'voice', 'character': key, 'lora_used': False,
                      **{field: getattr(spec, field) for field in REFERENCE_FIELDS}}
                for key, spec in fallback.items()}
        for key, voice in registry['voices'].items():
            data[key] = {'id': key, 'object': 'voice', 'character': voice['character'], 'lora_used': True,
                         'ref_wav': None, 'ref_latent': None, 'ref_latents': None, 'ref_embed': None,
                         'ref_wavs': [str(inside(pack_root, p)) for p in voice['ref_wavs']],
                         'no_ref': voice['no_ref']}
        for cid, character in registry['characters'].items():
            if cid not in registry['voices']:
                data[cid] = {**data[character['default_voice']], 'id': cid}
        return {'object': 'list', 'data': [data[key] for key in sorted(data)]}

    @app.post('/v1/reload', dependencies=auth)
    def reload_registry(payload: ReloadRequest | None = None):
        nonlocal snapshot
        with reload_lock:
            try:
                if payload is not None and payload.reimport:
                    scan_packs([import_source], pack_root)
                    write_registry(pack_root)
                snapshot = load_voices(pack_root, legacy_root)
            except (OSError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return {'status': 'ok', **counts()}

    def run_synthesis(chunks, adapter, options):
        nonlocal loading
        with gpu_lock:
            if not engine.status()['loaded']:
                loading = True
                try:
                    engine.load()
                finally:
                    loading = False
            return [engine.synthesize(chunk, lora_dir=adapter, options=options) for chunk in chunks]

    @app.post('/v1/audio/speech', dependencies=auth)
    def speech(payload: legacy.SpeechRequest):
        if payload.model not in {legacy.settings.model_name, 'tts-1', 'tts-1-hd', 'gpt-4o-mini-tts'}:
            raise HTTPException(status_code=400, detail=f'Unsupported model: {payload.model}')
        if not payload.input.strip():
            raise HTTPException(status_code=400, detail='input must contain non-whitespace text.')
        try:
            fmt = normalize_response_format(payload.response_format, default=legacy.settings.default_response_format)
            spec, adapter, defaults = resolve_voice(payload, snapshot, pack_root, legacy_root)
            for key, value in defaults.items():
                if value != '' and option(payload, key) is None:
                    setattr(payload.irodori, key, value)
            request = legacy._build_sampling_request(payload, spec)
            if request.lora_adapter:
                raise ValueError('Choose a registered voice to select its LoRA adapter.')
            legacy._validate_sampling_request(request)
            chunks = legacy._speech_chunks(payload, request)
            options = asdict(request)
            del options['text']
            for name, default, lower, upper in (
                    ('deess', 0, 0, 1), ('lowpass_hz', 20000, 1, 24000),
                    ('normalize_dbfs', -0.5, -120, 0)):
                value = float(option(payload, name, default))
                if not math.isfinite(value) or not lower <= value <= upper:
                    raise ValueError(f'{name} must be between {lower} and {upper}')
                options[name] = value
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        headers = {'X-Irodori-Voice-Resolved': spec.voice_id,
                   'X-Irodori-Lora-Used': str(adapter is not None).lower()}
        if legacy._stream_format_is_sse(payload.stream_format):
            def events():
                try:
                    for index, chunk in enumerate(chunks):
                        (audio, rate, stats), = run_synthesis([chunk], adapter, options)
                        data = encode_audio(torch.as_tensor(audio), rate, fmt)
                        yield legacy._sse_event('audio_chunk', {'index': index, 'text': chunk, 'format': fmt,
                            'media_type': CONTENT_TYPES[fmt], 'audio_base64': base64.b64encode(data).decode(),
                            'seed': stats.get('seed'), 'total_to_decode': stats['synth_ms'] / 1000})
                    yield legacy._sse_event('done', {'chunks': len(chunks)})
                except (ValueError, OSError, RuntimeError) as exc:
                    yield legacy._sse_error_event(str(exc), code='stream_error')
            return StreamingResponse(events(), media_type='text/event-stream', headers=headers)

        try:
            results = run_synthesis(chunks, adapter, options)
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except torch.cuda.OutOfMemoryError as exc:
            raise HTTPException(status_code=503, detail='Insufficient free CUDA memory for Irodori synthesis.') from exc
        stats = [item[2] for item in results]
        synth_ms = sum(row['synth_ms'] for row in stats)
        headers.update({
            'Content-Disposition': f'attachment; filename="speech.{fmt}"',
            'X-Irodori-Synth-Ms': f'{synth_ms:.2f}',
            'X-Irodori-Lora-Ms': f'{sum(row["lora_ms"] for row in stats):.2f}',
            'X-Irodori-Latent-Cache-Hit': str(all(row['latent_cache_hit'] for row in stats)).lower(),
            'X-Irodori-Peak-Vram-Mib': str(max(row['peak_vram_mib'] for row in stats)),
            'X-Irodori-Postproc-Ms': f'{sum(row["postproc_ms"] for row in stats):.2f}',
            'X-Irodori-Total-To-Decode': f'{synth_ms / 1000:.6f}',
        })
        if stats[0].get('seed') is not None:
            headers['X-Irodori-Seed'] = str(stats[0]['seed'])
        if 'peak_reserved_vram_mib' in stats[0]:
            headers['X-Irodori-Peak-Reserved-Vram-Mib'] = str(max(row['peak_reserved_vram_mib'] for row in stats))
        audio = torch.cat([torch.as_tensor(item[0]) for item in results])
        return Response(encode_audio(audio, results[0][1], fmt), media_type=CONTENT_TYPES[fmt], headers=headers)

    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', default=os.getenv('IRODORI_PORT', '8088'), type=int)
    parser.add_argument('--checkpoint', type=Path, default=os.getenv('IRODORI_CHECKPOINT') or CHECKPOINT)
    parser.add_argument('--no-preload', action='store_true')
    parser.add_argument('--reload-registry', action='store_true')
    args = parser.parse_args()
    if args.reload_registry:
        write_registry()
    torch.set_num_threads(4)
    torch.set_num_interop_threads(1)
    import uvicorn
    uvicorn.run(create_app(FastIrodoriLoraEngine(args.checkpoint, codec_repo=legacy.settings.codec_repo),
                           preload=not args.no_preload), host='127.0.0.1', port=args.port)


if __name__ == '__main__':
    main()
