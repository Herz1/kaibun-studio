"""Import local Irodori voice packs and rebuild their registry."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tempfile
import urllib.error
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[2]
PACKS = ROOT / 'library' / 'irodori-lora'
SOURCE = ROOT / 'inputs' / 'voice-packs'
ID = re.compile(r'[a-zA-Z0-9_-]+')
META_FILES = {'api_settings.json', 'audio_postproc.py', 'api_server.py', 'start_api_bf16.py',
              'README.md', 'NOTICE.txt'}
ALIASES = {
    'mgr': 'meguru', 'ama': 'amana', 'ten': 'tenka', 'chi': 'chiyuki',
    'fyk': 'fuyuko', 'nck': 'nichika', 'mkt': 'mikoto', 'ash': 'asahi', 'jur': 'juri',
    'sakuragimano': 'mano', 'kazano hiori': 'hiori', 'hachimiya meguru': 'meguru',
    'osaki amana': 'amana', 'osaki tenka': 'tenka', 'kuwayama chiyuki': 'chiyuki',
    'mayuzumi fuyuko': 'fuyuko', '櫻木真乃': 'mano', '風野灯織': 'hiori', '八宮めぐる': 'meguru',
    '大崎甘奈': 'amana', '大崎甜花': 'tenka', '桑山千雪': 'chiyuki', '黛冬優子': 'fuyuko',
}
EMOTION_GROUPS = (
    ('neutral', 'calm', 'normal'), ('thinking', 'puzzled', 'confused'),
    ('angry', 'serious', 'stern'), ('tsun', 'tsundere', 'angry', 'serious'),
    ('gentle', 'soft', 'warm', 'calm'), ('confident', 'determined', 'serious'),
    ('excited', 'energetic', 'happy'), ('nervous', 'anxious', 'shy'),
    ('business', 'front', 'public', 'omote'), ('honne', 'back', 'private', 'true'),
    ('surprised', 'surprise', 'shock'), ('sad', 'tearful'), ('happy', 'cheerful'),
)


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def name_candidates(member):
    name = member.filename
    if member.flag_bits & 0x800 or name.isascii():
        return [name]
    raw_variants = [name.encode('cp437')]
    # Windows GBK/CP932 ZIP creators can turn a trailing 0x5C byte inside a multi-byte
    # CJK character (e.g. 黒/乗) into '/'. Re-joining segments after refs/<voice>/ restores it.
    parts = name.split('/')
    if 'refs' in parts:
        idx = parts.index('refs')
        if len(parts) > idx + 3:
            prefix = '/'.join(parts[:idx + 2]) + '/'
            tail = '\\'.join(parts[idx + 2:])
            raw_variants.append((prefix + tail).encode('cp437'))
    decoded = []
    for raw in raw_variants:
        for encoding in ('utf-8', 'gbk', 'cp932'):
            try:
                candidate = raw.decode(encoding)
            except UnicodeDecodeError:
                continue
            if encoding == 'utf-8' and raw is raw_variants[0]:
                return [candidate, name]
            decoded.append(candidate)
    return list(dict.fromkeys([*decoded, name]))


def archive_path(name):
    name = name.replace('\\', '/')
    parts = name.rstrip('/').split('/')
    if any(part in ('', '.', '..') or ':' in part or part.endswith((' ', '.'))
           or PurePosixPath(part).is_reserved() for part in parts):
        return ()
    return tuple(parts)


def declared_references(voices):
    for spec in voices.values():
        if isinstance(spec, str):
            yield spec
        elif isinstance(spec, dict):
            if spec.get('ref_wav'):
                yield spec['ref_wav']
            yield from spec.get('ref_wavs') or ()


def inside(root, value):
    path = (root / value).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError(f'Path escapes voice directory: {value}')
    return path


def extract_pack(path, root):
    """Return the number of copied files, or None for a non-voice archive."""
    with zipfile.ZipFile(path) as archive:
        members = [(item, [archive_path(name) for name in name_candidates(item)])
                   for item in archive.infolist()
                   if not item.is_dir() and not stat.S_ISLNK(item.external_attr >> 16)]
        pack_roots = {parts[:-4] for _, names in members for parts in names
                      if len(parts) >= 4 and parts[-4] == 'characters'
                      and ID.fullmatch(parts[-3]) and parts[-2].startswith('lora')
                      and parts[-1] == 'adapter_config.json'}
        if not pack_roots:
            return None
        # A known reference spelling disambiguates byte sequences valid in both GBK and CP932.
        expected = set()
        for item, names in members:
            for parts in names:
                if (len(parts) >= 3 and parts[:-3] in pack_roots and
                        parts[-3] == 'characters' and parts[-1] == 'voices.json'):
                    for value in declared_references(json.loads(archive.read(item))):
                        rel = archive_path(value)
                        if rel:
                            expected.add(parts[:-1] + rel)
                    break
        copied = 0
        for item, names in members:
            choices = list(dict.fromkeys(parts for parts in names if parts))
            matched = next((parts for parts in choices if parts in expected), None)
            if not choices:
                continue
            if matched is None:
                # Prefer kana-bearing CP932 over a GBK interpretation of Japanese text.
                matched = next((parts for parts in choices
                                if re.search(r'[\u3040-\u30ff]', parts[-1])), choices[0])
            for prefix in sorted(pack_roots, key=len, reverse=True):
                if matched[:len(prefix)] != prefix:
                    continue
                rel = matched[len(prefix):]
                if len(rel) >= 3 and rel[0] == 'characters' and ID.fullmatch(rel[1]):
                    destination = inside(root, Path(*rel))
                elif len(rel) == 1 and rel[0] in META_FILES:
                    destination = inside(root, Path('_pack_meta', path.stem, rel[0]))
                else:
                    continue
                if destination.is_file() and destination.stat().st_size == item.file_size:
                    break
                destination.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as target:
                    pending = Path(target.name)
                    try:
                        with archive.open(item) as source:
                            shutil.copyfileobj(source, target)
                        target.close()
                        os.replace(pending, destination)
                        copied += 1
                    finally:
                        target.close()
                        pending.unlink(missing_ok=True)
                break
    return copied


def scan_packs(sources, root):
    imported = {}
    for source in sources:
        files = sorted(source.glob('*.zip')) if source.is_dir() else [source]
        for path in files:
            if path.suffix.lower() != '.zip' or not path.is_file() or not path.stat().st_size:
                continue
            try:
                copied = extract_pack(path, root)
            except zipfile.BadZipFile:
                # The central directory may be missing while a .zip is still downloading.
                if not zipfile.is_zipfile(path):
                    continue
                raise
            if copied is not None:
                imported[path.name] = copied
    return imported


def build_registry(root=PACKS):
    characters, voices, moods, aliases = {}, {}, {}, dict(ALIASES)
    profiles = ROOT / 'kbs/lore/data/character_profiles.json'
    if profiles.is_file():
        for profile in read_json(profiles)['characters']:
            for name in (profile.get('name_ja'), profile.get('name_zh')):
                if name:
                    aliases.setdefault(name, profile['id'])
    configs = [read_json(path) for path in sorted(root.glob('_pack_meta/*/api_settings.json'))]
    for directory in sorted((root / 'characters').glob('*')):
        cid = directory.name
        adapters = {}
        for candidate in sorted(directory.iterdir()):
            if (candidate.is_dir() and candidate.name.startswith('lora')
                    and (candidate / 'adapter_config.json').is_file()
                    and (candidate / 'adapter_model.safetensors').is_file()):
                adapters[candidate.name] = candidate
        if not adapters:
            continue
        default_lora = adapters.get('lora') or adapters.get('lora_omote') or next(iter(adapters.values()))
        specs = read_json(directory / 'voices.json') if (directory / 'voices.json').is_file() else {}
        refs_dir = directory / 'refs'
        for folder in sorted(refs_dir.glob('*')):
            if folder.is_dir():
                specs.setdefault(folder.name, {'ref_wavs': [
                    wav.relative_to(directory).as_posix() for wav in sorted(folder.glob('*.wav'))]})
        specs.setdefault(cid + '_noref', {'no_ref': True})
        config = next((c for c in reversed(configs) if cid in c.get('character_voice_map', {})), {})
        caption = config.get('character_caption_map', {}).get(cid, config.get('default_caption', ''))
        ids = []
        for voice_id, spec in specs.items():
            if not ID.fullmatch(voice_id):
                raise ValueError(f'Invalid Voice ID: {voice_id}')
            if isinstance(spec, str):
                spec = {'ref_wav': spec}
            refs = [inside(directory, value) for value in declared_references({voice_id: spec})]
            missing = [path for path in refs if not path.is_file()]
            if missing:
                raise ValueError(f'{voice_id}: missing reference {missing[0]}')
            if not refs and not spec.get('no_ref'):
                continue
            if voice_id in voices:
                raise ValueError(f'Duplicate Voice ID: {voice_id}')
            req_adapter = str(spec.get('lora_adapter') or '').strip()
            if req_adapter in adapters:
                lora = adapters[req_adapter]
            elif req_adapter:
                lora = inside(directory, req_adapter)
                if not ((lora / 'adapter_config.json').is_file() and (lora / 'adapter_model.safetensors').is_file()):
                    raise ValueError(f'{voice_id}: missing LoRA adapter {lora}')
            else:
                # Infer persona adapter if multiple adapters exist (e.g. fuyuko_honne_* -> lora_honne)
                inferred = next((ad for aname, ad in adapters.items()
                                 if aname.startswith('lora_') and f'_{aname[5:]}' in voice_id), None)
                lora = inferred or default_lora
            voices[voice_id] = {
                'character': cid, 'lora_dir': lora.relative_to(root).as_posix(),
                'ref_wavs': [p.relative_to(root.resolve()).as_posix() for p in refs],
                'no_ref': bool(spec.get('no_ref')), 'caption': spec.get('caption') or caption,
                'cfg_scale_speaker': spec.get('cfg_scale_speaker', 3.5),
                'cfg_scale_text': spec.get('cfg_scale_text', config.get('cfg_scale_text', 2.9)),
                'num_steps': spec.get('num_steps', 24),
                'deess': spec.get('deess', 0.25),
            }
            ids.append(voice_id)
        defaults = [c.get('character_voice_map', {}).get(cid) for c in reversed(configs)]
        defaults.extend(f'{cid}{suffix}' for suffix in ('_neutral', '_calm', '', '_noref'))
        characters[cid] = {'path': directory.relative_to(root).as_posix(),
                           'lora_dir': default_lora.relative_to(root).as_posix(),
                           'lora_dirs': {k: v.relative_to(root).as_posix() for k, v in adapters.items()},
                           'default_voice': next((item for item in defaults if item in ids), ids[0]),
                           'voices': sorted(ids)}
        moods[cid] = {voice_id[len(cid) + 1:]: voice_id for voice_id in ids
                      if voice_id.startswith(cid + '_') and not voices[voice_id]['no_ref']}
        # Map business_* aliases onto omote_* voices when a character separates omote/honne
        for k, v in list(moods[cid].items()):
            if k.startswith('omote_'):
                moods[cid].setdefault('business_' + k[6:], v)
    for config in configs:
        for alias, voice_id in config.get('character_voice_map', {}).items():
            if voice_id in voices and alias not in characters:
                aliases[alias] = voices[voice_id]['character']
        for role, mapping in config.get('emotion_voice_map', {}).items():
            cid = aliases.get(role, role)
            if cid in characters:
                moods[cid].update({key.lower(): value for key, value in mapping.items()
                                   if value in characters[cid]['voices']})
    for mapping in moods.values():
        direct = dict(mapping)
        for group in EMOTION_GROUPS:
            selected = next((direct[key] for key in group if key in direct), None)
            if selected:
                for key in group:
                    mapping.setdefault(key, selected)
    return {'characters': characters, 'voices': voices, 'emotion_voice_map': moods,
            'character_aliases': aliases}


def write_registry(root=PACKS):
    registry = build_registry(root)
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', newline='\n',
                                     dir=root, delete=False) as handle:
        path = Path(handle.name)
        try:
            json.dump(registry, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write('\n')
            handle.close()
            os.replace(path, root / 'registry.json')
        finally:
            handle.close()
            path.unlink(missing_ok=True)
    return registry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archives', nargs='*', type=Path)
    parser.add_argument('--source', action='append', type=Path, help='ZIP file or directory (repeatable)')
    parser.add_argument('--reload-url', default='http://127.0.0.1:8088/v1/reload')
    args = parser.parse_args()
    sources = list(args.source or []) + args.archives or [SOURCE]
    imported = scan_packs(sources, PACKS)
    registry = write_registry()
    print(f'Packs: {len(imported)}, files copied: {sum(imported.values())}, '
          f'characters: {len(registry["characters"])}, Voice IDs: {len(registry["voices"])}')
    if args.reload_url:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(urllib.request.Request(args.reload_url, data=b'{}', method='POST',
                                                   headers={'Content-Type': 'application/json'}), timeout=5):
                print('Live registry reloaded.')
        except urllib.error.HTTPError as exc:
            print(f'Registry written. Live reload returned HTTP {exc.code}.')
        except (urllib.error.URLError, TimeoutError):
            print('Registry written. Live reload skipped because Irodori is unreachable.')


if __name__ == '__main__':
    main()
