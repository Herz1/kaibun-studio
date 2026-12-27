"""临时素材库中的参考音频管理、角色资料和本机 HTTP 接口回归测试。"""
from __future__ import annotations

import base64
import http.client
import io
import json
import os
import tempfile
import threading
import unittest
import wave
from contextlib import ExitStack, closing
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import assets_setup

# 单独运行本模块时，core 在导入阶段就会创建目录，必须提前隔离。
_startup = tempfile.TemporaryDirectory()
unittest.addModuleCleanup(_startup.cleanup)
with patch.dict(os.environ, KAIBUN_TEST_ROOT=_startup.name):
    import core
    import asset_imports
    import audio_tools
    import music
    import server
    import sound_cache
    import voice_routing


def silent_wav():
    data = io.BytesIO()
    with wave.open(data, 'wb') as wav:
        wav.setparams((1, 2, 16000, 0, 'NONE', ''))
        wav.writeframes(b'\0\0' * 4800)
    return data.getvalue()


class VoiceReferenceTest(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.library = self.root / 'library'
        self.work = self.root / 'work'
        self.library.mkdir()
        (self.work / 'audio').mkdir(parents=True)
        config = core.read_json(core.ROOT / 'config.json')
        config['eidolon_root'] = ''
        paths = dict(LIBRARY=self.library, WORK=self.work, OUTPUTS=self.root / 'outputs',
                     PROJECTS=self.root / 'projects', SOURCE=self.root, CONFIG=config)
        # 这些模块在导入时绑定了路径常量，必须同时替换。
        for module in (core, server, audio_tools, music, sound_cache, voice_routing):
            stack.enter_context(patch.multiple(module, **{k: v for k, v in paths.items() if hasattr(module, k)}))
        stack.enter_context(patch.dict(core.MOUNTS, library=self.library, audio=self.work / 'audio',
                                       outputs=core.OUTPUTS, clear=True))
        stack.enter_context(patch.multiple(core, _CATALOG_KEY=None, _CATALOG_VALUE=None))
        stack.enter_context(patch.object(music, 'LEVELS', self.library / 'audio_levels.json'))
        stack.enter_context(patch.object(sound_cache, 'CATALOG', self.library / 'sound_candidates.json'))
        self.imports = self.library / 'imports.json'
        self.profiles = self.library / 'voice_profiles.json'
        self.voices = self.library / 'voices'
        self.wav = silent_wav()

    def import_voice(self, character='madoka'):
        return asset_imports.import_bytes(self.wav, 'mano.wav', kind='voice', character=character)

    def sync(self, character='mano', filename='game.wav'):
        folder = self.voices / character
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / filename
        target.write_bytes(self.wav)
        manifest = folder / 'manifest.json'
        core.atomic_json(manifest, core.read_json(manifest, []) + [{'file': filename, 'seconds': .3}])
        return target

    def assert_converted(self, path):
        with wave.open(str(path), 'rb') as wav:
            self.assertEqual((wav.getframerate(), wav.getnchannels(), wav.getnframes()), (48000, 1, 14400))

    def test_import_move_delete(self):
        item = self.import_voice()
        identity = item['id']
        filename = identity + '.wav'
        original = self.library / 'imports' / filename
        old = self.voices / 'madoka' / filename
        new = self.voices / 'mano' / filename
        self.assertEqual(core.read_json(self.imports), [item])
        self.assertEqual(original.read_bytes(), self.wav)
        self.assert_converted(old)
        self.assertEqual(core.catalog()['references']['madoka'], 1)
        core.atomic_json(self.profiles, {'madoka': {'files': ['madoka/' + filename, 'madoka/keep.wav']},
                                        'mano': {'files': ['mano/' + filename], 'style': 'calm'}})
        core.atomic_json(self.library / 'labels.json', {identity: {'name': '真乃'}, 'keep': {}})
        moved = asset_imports.reassign_voice_import(identity, 'mano')
        self.assertEqual(moved, {'ok': True, 'moved': True, 'from': 'madoka', 'to': 'mano',
                                 'item': dict(item, character='mano')})
        self.assertEqual(core.read_json(self.imports), [moved['item']])
        self.assertFalse(old.exists())
        self.assert_converted(new)
        self.assertEqual(original.read_bytes(), self.wav)
        self.assertEqual(core.read_json(self.profiles)['madoka']['files'], ['madoka/keep.wav'])
        refs = core.catalog()['references']
        self.assertEqual((refs['madoka'], refs['mano']), (0, 1))
        self.assertFalse(asset_imports.reassign_voice_import(identity, 'mano')['moved'])
        self.assertEqual(asset_imports.delete_import(identity),
                         dict(ok=True, id=identity, kind='voice', character='mano', name='mano.wav'))
        self.assertFalse(original.exists())
        self.assertFalse(new.exists())
        self.assertEqual(core.read_json(self.imports), [])
        self.assertEqual(core.read_json(self.profiles)['mano'], {'files': [], 'style': 'calm'})
        self.assertEqual(core.read_json(self.library / 'labels.json'), {'keep': {}})
        self.assertEqual(core.catalog()['references']['mano'], 0)

    def test_rebuild_missing_wav_and_report_missing_source(self):
        item = self.import_voice()
        filename = item['id'] + '.wav'
        (self.voices / 'madoka' / filename).unlink()
        asset_imports.reassign_voice_import(item['id'], 'mano')
        target = self.voices / 'mano' / filename
        self.assert_converted(target)
        target.unlink()
        core.asset_path(item['url']).unlink()
        with self.assertRaisesRegex(ValueError, '原参考音频文件已丢失'):
            asset_imports.reassign_voice_import(item['id'], 'madoka')
        self.assertEqual(core.read_json(self.imports)[0]['character'], 'mano')

    def test_locked_source_and_index_failure_roll_back(self):
        item = self.import_voice()
        filename = item['id'] + '.wav'
        old, new = (self.voices / c / filename for c in ('madoka', 'mano'))
        expected = old.read_bytes()
        unlink = Path.unlink

        def locked(path, **kwargs):
            if path == old:
                raise PermissionError
            return unlink(path, **kwargs)

        with patch.object(Path, 'unlink', locked), patch('asset_imports.time.sleep') as sleep:
            with self.assertRaisesRegex(ValueError, '音频文件正在被占用'):
                asset_imports.reassign_voice_import(item['id'], 'mano')
            self.assertEqual(sleep.call_count, 3)
            sleep.assert_called_with(.05)
        self.assertFalse(new.exists())
        self.assertEqual(old.read_bytes(), expected)
        with patch.object(core, 'atomic_json', side_effect=OSError):
            with self.assertRaises(OSError):
                asset_imports.reassign_voice_import(item['id'], 'mano')
        self.assertFalse(new.exists())
        self.assertEqual(old.read_bytes(), expected)
        self.assertEqual(core.read_json(self.imports), [item])

    def test_move_preserves_existing_destination(self):
        item = self.import_voice()
        target = self.sync('mano', item['id'] + '.wav')
        with self.assertRaisesRegex(ValueError, '目标角色已有同名参考音频'):
            asset_imports.reassign_voice_import(item['id'], 'mano')
        self.assertEqual(target.read_bytes(), self.wav)
        self.assert_converted(self.voices / 'madoka' / target.name)
        self.assertEqual(core.read_json(self.imports), [item])

    def test_reject_redirected_subdirectories(self):
        outside = self.root / 'outside'
        outside.mkdir()
        target = outside / 'game.wav'
        target.write_bytes(self.wav)
        self.voices.mkdir()
        for link in (self.library / 'imports', self.voices / 'mano'):
            assets_setup.create_dir_link(link, outside)
            self.addCleanup(assets_setup.remove_dir_link, link)
        item = dict(id='game', kind='se', url='/media/library/imports/game.wav')
        core.atomic_json(self.imports, [item])
        with self.assertRaises(ValueError):
            asset_imports.delete_import('game')
        with self.assertRaises(ValueError):
            asset_imports.delete_synced_voice_reference('mano', 'game.wav')
        self.assertEqual(target.read_bytes(), self.wav)
        self.assertEqual(core.read_json(self.imports), [item])

    def test_public_voice_and_linked_library(self):
        extra = [{'id': 'narrator', 'nameZh': '旁白', 'title': '测试', 'custom': {'key': 1}}]
        core.atomic_json(self.library / 'public_voices.json', extra)
        link = self.root / 'linked'
        assets_setup.create_dir_link(link, self.library)
        self.addCleanup(assets_setup.remove_dir_link, link)
        with patch.object(core, 'LIBRARY', link), patch.dict(core.MOUNTS, library=link):
            item = self.import_voice('narrator')
            catalog = core.catalog()
            self.assertEqual(catalog['extraVoices'], extra)
            self.assertEqual(catalog['references']['narrator'], 1)
            self.assertEqual(catalog['stats']['references'], 1)
            asset_imports.reassign_voice_import(item['id'], 'mano')
            asset_imports.reassign_voice_import(item['id'], 'narrator')
            asset_imports.delete_import(item['id'])
            self.assertEqual(core.catalog()['references']['narrator'], 0)

    def test_locked_import_is_retryable(self):
        item = self.import_voice()
        source = core.asset_path(item['url'])
        wav = self.voices / 'madoka' / source.name
        unlink = Path.unlink
        attempts = 0

        def locked(path, **kwargs):
            nonlocal attempts
            if path == source:
                attempts += 1
                if attempts <= 5:
                    raise PermissionError
            return unlink(path, **kwargs)

        with patch.object(Path, 'unlink', locked), patch('asset_imports.time.sleep'):
            with self.assertRaisesRegex(ValueError, '音频文件正在被占用'):
                asset_imports.delete_import(item['id'])
            self.assertEqual(core.read_json(self.imports), [item])
            self.assertTrue(source.exists() and wav.exists())
            asset_imports.delete_import(item['id'])
        self.assertEqual(attempts, 6)
        self.assertFalse(source.exists() or wav.exists())

    def test_locked_converted_wav_preserves_original(self):
        item = self.import_voice()
        source = core.asset_path(item['url'])
        wav = self.voices / 'madoka' / source.name
        unlink = Path.unlink

        def locked(path, **kwargs):
            if path == wav:
                raise PermissionError
            return unlink(path, **kwargs)

        with patch.object(Path, 'unlink', locked), patch('asset_imports.time.sleep'):
            with self.assertRaisesRegex(ValueError, '音频文件正在被占用'):
                asset_imports.delete_import(item['id'])
        self.assertEqual(source.read_bytes(), self.wav)
        self.assertEqual(list(wav.parent.iterdir()), [wav])
        self.assert_converted(wav)
        self.assertEqual(core.read_json(self.imports), [item])
        asset_imports.delete_import(item['id'])
        self.assertFalse(source.exists() or wav.exists())

    def test_clear_scopes_and_other_characters(self):
        synced = self.sync()
        note = synced.with_name('note.txt')
        note.write_text('保留', encoding='utf-8')
        other = self.import_voice()
        self.import_voice('mano')
        self.import_voice('mano')
        self.assertEqual(asset_imports.clear_voice_references('mano'),
                         dict(ok=True, character='mano', scope='imported', removed=2))
        self.assertTrue(synced.exists())
        self.assertEqual(core.catalog()['references']['mano'], 1)
        self.import_voice('mano')
        core.atomic_json(self.profiles, {'mano': {'files': ['mano/game.wav']}})
        self.assertEqual(asset_imports.clear_voice_references('mano', 'all')['removed'], 2)
        self.assertFalse(synced.exists())
        self.assertEqual(core.read_json(synced.parent / 'manifest.json'), [])
        self.assertEqual(core.read_json(self.profiles)['mano']['files'], [])
        self.assertTrue(note.exists())
        self.assertEqual(core.read_json(self.imports), [other])
        self.assertEqual(core.catalog()['references']['mano'], 0)
        self.assertEqual(core.catalog()['references']['madoka'], 1)

    def test_clear_only_removes_registered_wavs(self):
        synced = self.sync()
        folder = synced.parent
        unlisted = folder / 'local.wav'
        unlisted.write_bytes(self.wav)
        manifest = folder / 'manifest.json'
        rows = core.read_json(manifest)
        core.atomic_json(manifest, rows + [{'file': '../outside.wav'}])
        with self.assertRaisesRegex(ValueError, '参考音频文件名无效'):
            asset_imports.clear_voice_references('mano', 'all')
        self.assertTrue(synced.is_file())
        core.atomic_json(manifest, rows)
        self.assertEqual(asset_imports.clear_voice_references('mano', 'all')['removed'], 1)
        self.assertTrue(unlisted.is_file())
        self.assertEqual(core.catalog()['references']['mano'], 1)
        asset_imports.delete_synced_voice_reference('mano', 'local.wav')
        self.assertFalse(unlisted.exists())

    def test_reject_invalid_paths_ids_and_scope(self):
        target = self.sync()
        for filename in ('../a.wav', 'foo/bar.wav', 'foo\\a.wav', 'note.txt', '', None, 'a..b.wav', 'a:b.wav'):
            with self.subTest(filename=filename), self.assertRaisesRegex(ValueError, '参考音频文件名无效'):
                asset_imports.delete_synced_voice_reference('mano', filename)
        with self.assertRaisesRegex(ValueError, '找不到该参考音频'):
            asset_imports.delete_synced_voice_reference('mano', 'missing.wav')
        with self.assertRaisesRegex(ValueError, '找不到该手动导入素材'):
            asset_imports.delete_import('missing')
        with self.assertRaisesRegex(ValueError, '找不到该手动导入的参考音频'):
            asset_imports.reassign_voice_import('missing', 'mano')
        with self.assertRaisesRegex(ValueError, '请选择有效角色'):
            asset_imports.reassign_voice_import('missing', 'unknown')
        with self.assertRaisesRegex(ValueError, '清空范围无效'):
            asset_imports.clear_voice_references('mano', 'everything')
        with self.assertRaises(ValueError):
            asset_imports.clear_voice_references('../mano', 'all')
        with self.assertRaises(ValueError):
            asset_imports.delete_import('../game')
        bad = dict(id='game', kind='voice', character='mano', url='/media/library/imports/%2e%2e/voices/mano/game.wav')
        core.atomic_json(self.imports, [bad])
        with self.assertRaises(ValueError):
            asset_imports.delete_import('game')
        with self.assertRaises(ValueError):
            asset_imports.clear_voice_references('mano', 'all')
        self.assertEqual(target.read_bytes(), self.wav)
        self.assertEqual(core.read_json(self.imports), [bad])

    def test_sound_preview_and_bindings(self):
        item = asset_imports.import_bytes(self.wav, 'effect.wav', 'se')
        preview = self.work / 'audio' / 'preview.wav'
        preview.write_bytes(self.wav)
        report = preview.with_name('preview.wav.json')
        core.atomic_json(report, {})
        levels = self.library / 'audio_levels.json'
        bindings = self.library / 'music_bindings.json'
        core.atomic_json(levels, {item['url']: {'previewUrl': '/media/audio/preview.wav'}, 'other': {}})
        core.atomic_json(bindings, dict(first=item['id'], second=item['id'], third='other'))
        asset_imports.delete_import(item['id'])
        self.assertFalse(preview.exists())
        self.assertFalse(report.exists())
        self.assertEqual(core.read_json(levels), {'other': {}})
        self.assertEqual(core.read_json(bindings), {'third': 'other'})

    def test_music_preview_outside_work_is_preserved(self):
        item = asset_imports.import_bytes(self.wav, 'bgm.wav', 'bgm')
        other = self.library / 'other.wav'
        other.write_bytes(self.wav)
        report = self.library / 'other.wav.json'
        core.atomic_json(report, {})
        levels = self.library / 'audio_levels.json'
        self.assertIn(item['url'], core.read_json(levels))
        core.atomic_json(levels, {item['url']: {'previewUrl': '/media/library/other.wav'}})
        asset_imports.delete_import(item['id'])
        self.assertEqual(core.read_json(levels), {})
        self.assertFalse(core.asset_path(item['url']).exists())
        self.assertEqual(other.read_bytes(), self.wav)
        self.assertTrue(report.is_file())

    def test_image_import_deletion(self):
        from PIL import Image
        data = io.BytesIO()
        Image.new('RGB', (2, 2)).save(data, format='PNG')
        item = asset_imports.import_bytes(data.getvalue(), '背景.png', 'background')
        self.assertEqual(core.catalog()['backgrounds'], [item])
        self.assertEqual(asset_imports.delete_import(item['id'])['kind'], 'background')
        self.assertFalse(core.asset_path(item['url']).exists())
        self.assertEqual(core.catalog()['backgrounds'], [])

    def test_character_profiles_and_toml(self):
        roster = {c['id']: c for c in core.characters()}
        self.assertEqual(len(roster), 31)
        self.assertEqual(len({c['color'] for c in roster.values()}), 31)
        for identity, c in roster.items():
            male = identity in ('producer', 'president')
            self.assertEqual(c['gender'], 'male' if male else 'female')
            self.assertEqual(c['personType'], identity if male else 'staff' if identity == 'hazuki' else 'idol')
            self.assertRegex(c['color'], r'^#[0-9a-fA-F]{6}$')
        self.assertEqual([roster[c]['color'] for c in ('madoka', 'mano', 'hazuki')],
                         ['#be1e3e', '#ffbad6', '#5fb4e5'])
        toml = self.root / 'characters/characters.toml'
        toml.parent.mkdir()
        toml.write_text('characters = [\n'
                        '{id="hazuki", idol_id=29, name="葉月", color="#123456"},\n'
                        '{id="president", idol_id=31, name="社長"},\n'
                        '{id="new", idol_id=32, name="新人"}]\n', encoding='utf-8')
        core.CONFIG['eidolon_root'] = str(self.root)
        staff, president, new = core.characters()
        self.assertEqual((staff['personType'], staff['gender'], staff['color']), ('staff', 'female', '#123456'))
        self.assertEqual((president['personType'], president['gender']), ('president', 'male'))
        self.assertEqual((new['personType'], new['gender']), ('idol', 'female'))

    def test_irodori_stale_and_valid_profile(self):
        item = self.import_voice('mano')
        line = {'text': 'はい。', 'speaker': 'mano'}
        core.atomic_json(self.profiles, {'mano': {'files': ['mano/missing.wav']}})
        route = audio_tools.audio_route(line, provider='irodori')
        self.assertEqual(route['refs'], [self.voices / 'mano' / (item['id'] + '.wav')])
        synced = self.sync()
        core.atomic_json(self.profiles, {'mano': {'files': ['mano/missing.wav', 'mano/game.wav']}})
        self.assertEqual(audio_tools.audio_route(line, provider='irodori')['refs'], [synced])

    def start_http(self):
        service = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        self.addCleanup(service.server_close)
        core.CONFIG['port'] = service.server_port
        worker = threading.Thread(target=service.serve_forever, args=(.02,), daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(service.shutdown)

        def call(route, body=None, status=200, origin=None):
            port = service.server_port
            headers = {'Content-Type': 'application/json', 'Origin': origin or f'http://127.0.0.1:{port}'}
            with closing(http.client.HTTPConnection('127.0.0.1', port, timeout=15)) as conn:
                conn.request('GET' if body is None else 'POST', '/api/' + route,
                             None if body is None else json.dumps(body), headers)
                response = conn.getresponse()
                data = json.load(response)
                self.assertEqual(response.status, status, data)
                return data
        return call

    def test_http_import_move_delete_clear_and_type_checks(self):
        call = self.start_http()
        body = dict(name='mano.wav', data=base64.b64encode(self.wav).decode(), kind='voice', character='madoka')
        item = call('import', body)
        identity = item['id']
        moved = call('voice-ref/move', dict(id=identity, character='mano'))
        self.assertEqual(moved['item']['character'], 'mano')
        self.assertTrue((self.voices / 'mano' / (identity + '.wav')).is_file())
        call('voice-ref/delete', dict(id=identity), 403, origin='https://example.invalid')
        self.assertEqual(call('voice-ref/delete', dict(id=identity, kind='other'), 400)['error'], '参考音频类型无效')
        self.assertTrue(call('voice-ref/delete', dict(id=identity))['ok'])
        self.assertFalse(core.asset_path(item['url']).exists())
        self.assertEqual(core.catalog()['references']['mano'], 0)
        synced = self.sync('madoka')
        call('import', body)
        self.assertEqual(call('voice-ref/clear', dict(character='madoka'))['removed'], 1)
        self.assertTrue(synced.is_file())
        self.assertEqual(call('voice-ref/clear', dict(character='madoka', scope='all'))['removed'], 1)
        self.assertFalse(synced.exists())
        sound = call('import', dict(body, kind='se'))
        call('voice-ref/delete', dict(id=sound['id']), 400)
        call('voice-ref/move', dict(id=sound['id'], character='mano'), 400)
        self.assertTrue(core.asset_path(sound['url']).is_file())
        self.assertEqual(call('import/delete', dict(id=sound['id']))['kind'], 'se')
        self.assertFalse(core.asset_path(sound['url']).exists())
        self.assertEqual(core.read_json(self.imports), [])

    def test_http_synced_deletion_and_missing_files(self):
        call = self.start_http()
        core.atomic_json(self.library / 'public_voices.json', [{'id': 'extra', 'nameZh': '测试'}])
        for character in ('mano', 'extra'):
            with self.subTest(character=character):
                target = self.sync(character)
                missing = self.sync(character, 'missing.wav')
                missing.unlink()
                manifest = target.parent / 'manifest.json'
                route = 'character?id=' + character
                self.assertEqual(call(route)['references'], [{'file': 'game.wav', 'seconds': .3}])
                core.atomic_json(self.profiles, {character: {'files': [character + '/game.wav']}})
                result = call('voice-ref/delete', dict(kind='synced', character=character, file=target.name))
                self.assertEqual(result, dict(ok=True, character=character, file=target.name))
                self.assertFalse(target.exists())
                self.assertEqual(core.read_json(self.profiles)[character]['files'], [])
                self.assertEqual(core.read_json(manifest), [{'file': 'missing.wav', 'seconds': .3}])
                self.assertEqual(call(route)['references'], [])
                asset_imports.delete_synced_voice_reference(character, missing.name)
                self.assertEqual(core.read_json(manifest), [])


if __name__ == '__main__':
    unittest.main()
