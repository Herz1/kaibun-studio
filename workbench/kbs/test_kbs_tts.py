"""用本地录音替身检查真实适配器的请求、质检和降级路径。"""
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import fish_audio
import fish_segments
import fish_v10
import speech_engine as host
from kbs.agents import tts
from kbs.rules import resolve


class AdapterTest(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(TemporaryDirectory()))
        self.line = dict(id='test', speaker='mano', text='はい。')
        self.voice = resolve.voice({},dict(speaker='mano', sub={'ja':'はい。'}))
        self.audio = self.root/'work/audio'
        self.audio.mkdir(parents=True)
        tts.fake(self.audio/'sample.wav', self.line, self.voice)
        self.stub(tts,'ROOT',self.root)
        self.stub(host,'AUDIO',self.audio)
        self.stub(host,'WORK',self.root/'host')
        self.qa = self.stub(host,'qa_audio',return_value={
            'passed':True, 'similarity':1, 'peak':.6, 'transcriptGate':{'passed':True}})

    def stub(self, obj, key, *args, **kwargs):
        return self.stack.enter_context(patch.object(obj,key,*args,**kwargs))

    def test_fish_routes_and_retries(self):
        self.stub(fish_audio,'ensure_free_offer')
        self.stub(fish_segments,'AUDIO',self.audio)
        self.stub(fish_audio,'request_audio',side_effect=AssertionError('禁止联网'))
        whole = self.stub(fish_v10,'take',side_effect=lambda *args: {'file':'sample.wav'})
        self.stub(fish_v10,'audit_take',side_effect=[{'passed':False},{'passed':True}])
        self.voice['tags'] = '[sad] はい。'
        dest = self.root/'whole.wav'
        self.assertTrue(tts.fish(dest,self.line,self.voice)['passed'])
        self.assertEqual(whole.call_count,2)
        segmented = self.stub(fish_segments,'produce_line',return_value={'file':'sample.wav','audit':{'passed':True}})
        self.voice.update(tags='はい。[break] いいえ。', temperature=.7, topP=.9)
        self.line['text']='はい。……いいえ。'
        self.assertTrue(tts.fish(self.root/'parts.wav',self.line,self.voice)['passed'])
        self.assertEqual(segmented.call_args.kwargs['temperature'],.7)
        self.assertEqual(segmented.call_args.kwargs['top_p'],.9)
        self.assertEqual(self.qa.call_count,2)

    def test_irodori_configuration_and_lifecycle(self):
        library = self.root/'library'
        self.stub(tts,'LIBRARY',library)
        ref = library/'voices/mano/reference.wav'
        ref.parent.mkdir(parents=True)
        ref.write_bytes((self.audio/'sample.wav').read_bytes())
        self.stub(host,'ensure_qa')
        manager = self.stub(host,'IrodoriManager').return_value
        request = self.stub(host,'irodori_request',return_value={'file':'sample.wav'})
        self.voice.update(caption='小さな声で', ref_wavs=['library/voices/mano/reference.wav'],
                          speed=.8, num_steps=17, cfg_scale_text=2.5, seed=1234)
        used = []
        @contextmanager
        def channel(name):
            used.append(name)
            yield
        self.assertTrue(tts.irodori(self.root/'iro.wav',self.line,self.voice,channel)['passed'])
        payload, seed, _ = request.call_args.args
        self.assertEqual((seed,payload['speaker'],payload['input']),(1234,'mano','はい。'))
        self.assertEqual(payload['irodori'],dict(caption='小さな声で', ref_wavs=[str(ref)], duration_scale=1.25,
                                                 cfg_scale_text=2.5, num_steps=17))
        self.assertEqual(used,['tts-irodori','qa-whisper'])
        manager.start.assert_called_once()
        manager.stop.assert_called_once()
        self.qa.assert_called_once()

    def test_irodori_uses_configured_service_without_local_launcher(self):
        url = 'http://127.0.0.1:19088'
        self.stub(host, 'ROOT', self.root)
        health = self.stub(host, 'request_json', return_value={'status': 'ok'})
        start = self.stub(host.subprocess, 'Popen')
        manager = host.IrodoriManager(url=url)
        manager.start()
        manager.stop()
        health.assert_called_once_with(url, '/health', timeout=2)
        start.assert_not_called()

    def test_irodori_missing_launcher_explains_configuration(self):
        self.stub(host, 'ROOT', self.root)
        self.stub(host, 'port_open', return_value=False)
        self.stub(host, 'request_json', side_effect=host.requests.ConnectionError)
        with self.assertRaisesRegex(RuntimeError, 'irodori_url.*start-irodori.ps1'):
            host.IrodoriManager().start()
