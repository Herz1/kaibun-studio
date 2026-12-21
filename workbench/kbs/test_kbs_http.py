"""在本机验收端口通过真实 HTTP 分发检查全部端点和增量事件。"""
import http.client
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

import server
from kbs import api


class EndpointTest(unittest.TestCase):
    def test_public_stage_assets(self):
        with ThreadingHTTPServer(('127.0.0.1', 0), server.Handler) as service, \
                patch.dict(server.CONFIG, port=service.server_port):
            worker = threading.Thread(target=service.serve_forever, daemon=True)
            worker.start()
            try:
                paths = ['/cinema_fx.js', '/heist_fx.js', '/mirai_fx.js', '/ruby_fx.js',
                         '/camellia-ed.js', '/narcissuu-theme.js', '/chain/chain-phone.js',
                         '/assets/ui/emblem-wing.png', '/assets/ui/stage-placeholder.jpg']
                blocked = ['/assets/ui/README.md', '/assets/ui/%2e%2e/other.png',
                           '/assets/ui/%5cother.jpg', '/unknown.js', '/media/unknown/other.png']
                for path in paths + blocked:
                    with self.subTest(path=path):
                        conn = http.client.HTTPConnection('127.0.0.1', service.server_port, timeout=5)
                        try:
                            conn.request('GET', path)
                            response = conn.getresponse()
                            self.assertIn(response.status, (200,) if path in paths else (400, 404))
                            self.assertTrue(response.read())
                        finally:
                            conn.close()
            finally:
                service.shutdown()
                worker.join()

    def test_http_lifecycle(self):
        identity = 'zz-http'
        query = '?id=' + identity
        with TemporaryDirectory() as temp, patch.object(api, 'ROOT', Path(temp)):
            with ThreadingHTTPServer(('127.0.0.1', 0), server.Handler) as service, \
                    patch.dict(server.CONFIG, port=service.server_port):
                worker = threading.Thread(target=service.serve_forever, daemon=True)
                worker.start()
                try:
                    def call(route, body=None, status=200):
                        conn = http.client.HTTPConnection('127.0.0.1', service.server_port, timeout=15)
                        try:
                            conn.request('GET' if body is None else 'POST', '/api/v11/' + route,
                                         None if body is None else json.dumps(body),
                                         {'Content-Type':'application/json'})
                            response = conn.getresponse()
                            data = json.load(response)
                            self.assertEqual(response.status, status, data)
                            return data
                        finally:
                            conn.close()

                    board = '# 测试\n@模式 manual\n== 午后\n真乃: はい。 || 好。'
                    self.assertEqual(call('import', dict(id=identity, kind='markup', text=board))['beats'], 1)
                    self.assertEqual(call('productions')[0]['id'], identity)
                    self.assertEqual(call('agents', dict(id=identity, set='single:gemini-api'))['agents'],
                                     dict.fromkeys(('outline','script','voicedir','direct'),'gemini-api'))
                    routes = dict.fromkeys(('outline','script','voicedir','direct'), ['openai-compat'])
                    self.assertEqual(call('agents', dict(id=identity, set=routes))['routes']['direct'],
                                     ['openai-compat','session'])
                    self.assertEqual(call('agents', dict(id=identity, set='trio'))['agents']['direct'], 'claude-cli')
                    call('agents', dict(id=identity, set={'direct':['agy']}), status=400)
                    self.assertEqual(call('production'+query)['sb']['agents'], 'trio')
                    call('agents', dict(id=identity, set='inherit'))
                    self.assertNotIn('agents', call('production'+query)['sb'])
                    beat = call('production'+query)['sb']['scenes'][0]['beats'][0]['id']
                    path = 'scenes/s01/beats/'+beat+'/face/eye'
                    edit = dict(by='human', reason='调整视线', ops=[dict(op='set', path=path, value='away')])
                    self.assertIsNone(call('patch', dict(id=identity, patch=edit, preview=True))['revision'])
                    revision = call('patch', dict(id=identity, patch=edit))['revision']
                    self.assertTrue(call('resolved'+query+'&scene=s01')[beat]['face.eye']['locked'])
                    refused = call('patch', dict(id=identity, patch={**edit,'by':'claude'}))
                    self.assertEqual(refused['rejected'][0]['path'], path)
                    self.assertTrue(call('rollback', dict(id=identity, revision=revision))['revision'])
                    last = call('events'+query)[-1]['seq']
                    result = call('run', dict(id=identity, engine='fake', scope={'beats':[beat]},
                                              stages=['voice','align','preview']))
                    stream = http.client.HTTPConnection('127.0.0.1', service.server_port, timeout=20)
                    try:
                        stream.request('GET','/api/v11/events'+query,
                                       headers={'Accept':'text/event-stream','Last-Event-ID':str(last)})
                        response = stream.getresponse()
                        self.assertEqual(response.status, 200)
                        self.assertIn('text/event-stream', response.getheader('Content-Type'))
                        deadline = time.monotonic()+30
                        while time.monotonic()<deadline:
                            line = response.readline()
                            if line.startswith(b'data: '):
                                event = json.loads(line[6:])
                                self.assertGreater(event['seq'],last)
                                last = event['seq']
                                if event['stage']=='run' and event['status']=='done':
                                    self.assertEqual(event['msg'],result['runId'])
                                    break
                        else:
                            self.fail('后台任务未结束')
                        response.close()
                    finally:
                        stream.close()
                    self.assertEqual(call('events'+query+'&since='+str(last)),[])
                    self.assertEqual(call('production'+query)['state']['voiced'],1)
                finally:
                    service.shutdown()
                    worker.join()
