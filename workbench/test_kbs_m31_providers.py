from contextlib import ExitStack, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

from kbs import cli
from kbs.agents import claude_director, contracts, gemini_agy, gemini_api, retry
from kbs.agents.providers import http, openai_compat, runtime
from kbs.pipeline import events, runner, workflow
from kbs.sb import model
from kbs.test_kbs_m2 import DIRECT, OUTLINE, SCRIPT


class Providers(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ,{'NO_PROXY':'localhost,127.0.0.1'},clear=True))
        self.folder = workflow.create(self.root,{'id':'inputs','idea':'予約カード'})

    def usage(self,provider):
        return model.read(runtime.budget.usage_path(self.folder,provider))

    def test_claude_cli_requests_each_role_contract(self):
        answers = {'outline':OUTLINE,'script':SCRIPT,'voice':{'beats':[]},'direct':DIRECT}
        for stage,expected in answers.items():
            with self.subTest(stage=stage), patch.object(claude_director,'discover',return_value=Path('claude.exe')), \
                 patch.object(claude_director.subprocess,'run',return_value=subprocess.CompletedProcess(
                     [],0,json.dumps({'structured_output':expected,'total_cost_usd':.01}),'')) as run:
                self.assertEqual(runtime.complete_provider(self.folder,'claude-cli',stage,'prompt',{},stage),expected)
                args = run.call_args.args[0]
                self.assertEqual(args[1:3],['-p','prompt'])
                self.assertEqual(args[args.index('--model')+1],'opus')
                self.assertEqual(json.loads(args[args.index('--json-schema')+1]),contracts.schema(stage))
                self.assertEqual(args[-4:],['--tools','','--max-turns','1'])
        self.assertEqual([r['total_cost_usd'] for r in self.usage('claude-cli')],[.01]*4)

    def test_anthropic_forces_the_named_tool_and_reads_its_input(self):
        result = {'content':[{'type':'text','text':'Prose'}, {'type':'tool_use','name':'outline','input':OUTLINE}]}
        with patch.dict(os.environ,ANTHROPIC_API_KEY='test-anthropic-secret'), \
             patch.object(gemini_api,'post',return_value=result) as post:
            actual = runtime.complete_provider(self.folder,'anthropic-api','outline','prompt',{},'key')
        url,body,headers = post.call_args.args
        self.assertEqual(url,'https://api.anthropic.com/v1/messages')
        self.assertEqual(body['tool_choice'],{'type':'tool','name':'outline'})
        self.assertEqual(body['tools'][0]['input_schema'],contracts.schema('outline'))
        self.assertEqual(headers['x-api-key'],'test-anthropic-secret')
        self.assertEqual(actual,OUTLINE)

    def test_gemini_schema_google_key_and_structured_direct_op(self):
        op = dict(op='set',path='scenes/s01/beats/a/face',valueJson='{"eye":"away"}',reason='转移视线')
        expected = {**DIRECT,'ops':[op]}
        result = {'candidates':[{'content':{'parts':[{'thought':True,'text':'hidden'},
                                                     {'text':json.dumps(expected)}]}}]}
        with patch.dict(os.environ,GOOGLE_API_KEY='test-google-secret',GEMINI_MODEL='models/demo'), \
             patch.object(gemini_api,'post',return_value=result) as post:
            actual = runtime.complete_provider(self.folder,'gemini-api','direct','ROLE PROMPT',{},'key')
        url,body,headers = post.call_args.args
        self.assertTrue(url.endswith('/models/demo:generateContent'))
        self.assertEqual(headers,{'x-goog-api-key':'test-google-secret'})
        self.assertTrue(body['contents'][0]['parts'][0]['text'].startswith('ROLE PROMPT'))
        shape = body['generationConfig']
        self.assertEqual(shape['responseMimeType'],'application/json')
        self.assertEqual(shape['responseSchema']['properties']['ops']['items']['properties']['valueJson'],{'type':'string'})
        self.assertEqual(actual['ops'][0]['value'],{'eye':'away'})

    def test_agy_profiles_detached_job_and_validator_repair(self):
        calls = []
        def command(script,*args):
            calls.append((script,args))
            if script=='agy-run.mjs':
                tier,path = args[:2]
                self.assertEqual(tier,'create')
                prompt = path.read_text('utf-8')
                value = {'beats':[]} if '上次输出未通过校验' in prompt else {}
                output = self.root/'data/runs/job/last.md'
                output.parent.mkdir(parents=True,exist_ok=True)
                output.write_text('```json\n'+json.dumps(value)+'\n```',encoding='utf-8')
                return 'launched agy job job'
            return ''
        with patch.object(gemini_agy,'home',return_value=self.root),patch.object(gemini_agy,'command',side_effect=command):
            actual = runtime.complete_provider(self.folder,'agy','voice','prompt',{},'key')
        self.assertEqual(actual,{'beats':[]})
        self.assertEqual([args[2] for name,args in calls if args[0]=='ack'],['fail','pass'])
        self.assertEqual([r['status'] for r in self.usage('agy')],['failed','done'])

    def test_openai_compat_retries_plain_json_after_schema_rejection(self):
        response = {'choices':[{'message':{'content':json.dumps(SCRIPT)}}]}
        with patch.dict(os.environ,OPENAI_API_KEY='test-openai-secret',OPENAI_MODEL='demo'), \
             patch.object(http,'post',side_effect=[http.ResponseError(400,'response_format json_schema unsupported'),response]) as post:
            actual = runtime.complete_provider(self.folder,'openai-compat','script','ROLE PROMPT',{},'key')
        first,second = [call.args[1] for call in post.call_args_list]
        self.assertTrue(first['response_format']['json_schema']['strict'])
        self.assertNotIn('response_format',second)
        retry_prompt = second['messages'][0]['content']
        self.assertIn('response_format json_schema unsupported',retry_prompt)
        self.assertIn('"required":["beats","notes"]',retry_prompt)
        self.assertEqual(actual,SCRIPT)

    def test_retry_budget_and_provider_errors_are_redacted(self):
        board = model.read(self.folder/'storyboard.json')
        board['budget'] = {'calls':{'openai-compat':2}}
        model.write(self.folder/'storyboard.json',board)
        key = 'test-key-never-stored'
        with patch.dict(os.environ,OPENAI_API_KEY=key,OPENAI_MODEL='demo'):
            errors = [http.ResponseError(503,key+' timeout a@example.com') for _ in range(2)]
            with patch.object(http,'post',side_effect=errors) as post,patch.object(retry,'wait') as wait, \
                 self.assertRaises(runtime.budget.Exhausted):
                runtime.complete_provider(self.folder,'openai-compat','outline','prompt',{},'key')
        self.assertEqual(post.call_count,2)
        self.assertEqual(wait.call_count,2)
        self.assertEqual([r['status'] for r in self.usage('openai-compat')],['failed','failed'])
        self.assertEqual(runtime.budget.remaining(self.folder,'openai-compat'),0)
        logs = list((self.folder/'runs/errors').glob('*.txt'))
        self.assertTrue(logs)
        for path in [*logs,self.folder/'events.jsonl']:
            saved = path.read_text('utf-8')
            self.assertNotIn(key,saved)
            self.assertNotIn('a@example.com',saved)
            self.assertIn('[redacted]',saved)

    def test_provider_echo_of_key_never_enters_cache(self):
        secret = 'test-key-in-answer'
        board = model.read(self.folder/'storyboard.json')
        board['agents'] = 'single:openai-compat'
        model.write(self.folder/'storyboard.json',board)
        with patch.dict(os.environ,OPENAI_API_KEY=secret,OPENAI_MODEL='demo'), \
             patch.object(openai_compat,'invoke',return_value={**OUTLINE,'notes':secret}):
            runner.run(self.folder,stages=['outline'])
        self.assertEqual(list((self.folder/'agents/outline').glob('*.json')),[])
        self.assertFalse((self.folder/'outline.json').exists())
        self.assertEqual(runner.state_of(self.folder)['scenes']['production']['outline']['status'],'waiting-claude')

    def test_single_openai_cli_new_runs_all_roles_via_loopback_http(self):
        seen = []
        folder = model.directory('single-story',self.root)
        class FakeCompletions(BaseHTTPRequestHandler):
            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                fmt = payload['response_format']['json_schema']
                stage = fmt['name']
                seen.append((stage,self.path,self.headers.get('Authorization'),fmt['strict'],payload['model']))
                if stage in ('voice','direct'):
                    beat = model.read(folder/'storyboard.json')['scenes'][0]['beats'][0]['id']
                if stage=='voice':
                    answer = {'beats':[dict(id=beat,voice={'speed':.96},reason='句速')]}
                elif stage=='direct':
                    prefix = 'scenes/s01/beats/'+beat
                    answer = {**DIRECT,'ops':[
                        dict(op='set',path=prefix+'/face/eye',valueJson='"left"',reason='聆听'),
                        dict(op='set',path=prefix+'/face/eye',valueJson='{',reason='坏操作'),
                        dict(op='set',path=prefix+'/sub/zh',valueJson='"不可改写"',reason='越权')]}
                elif stage=='outline':
                    answer = {**OUTLINE,'scenes':OUTLINE['scenes'][:1]}
                else:
                    answer = SCRIPT
                wire = json.dumps({'choices':[{'message':{'content':json.dumps(answer)}}]}).encode()
                self.send_response(200)
                self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(wire)))
                self.end_headers()
                self.wfile.write(wire)

            def log_message(self,*args):
                pass

        with ThreadingHTTPServer(('127.0.0.1',0),FakeCompletions) as server:
            server_thread = Thread(target=server.serve_forever,daemon=True)
            server_thread.start()
            try:
                with patch.dict(os.environ,OPENAI_API_KEY='test-loopback-secret',OPENAI_MODEL='demo',
                                OPENAI_BASE_URL=f'http://127.0.0.1:{server.server_port}/v1'), \
                     patch.object(runner,'media'),patch.object(workflow,'finish',side_effect=runner.summary), \
                     patch.object(workflow.prompts.director_tools,'plans',return_value=[]), \
                     patch.object(gemini_agy,'job',side_effect=AssertionError('unexpected agy')), \
                     patch.object(claude_director,'cli',side_effect=AssertionError('unexpected Claude')), \
                     patch.object(claude_director,'messages',side_effect=AssertionError('unexpected Anthropic')), \
                     patch.object(gemini_api,'invoke',side_effect=AssertionError('unexpected Gemini')), \
                     redirect_stdout(StringIO()):
                    result = cli.main(['new','single-story','--idea','Lost card','--cast','mano',
                                       '--agents','single:openai-compat'],self.root)
                    self.assertEqual(result,0,[(e['stage'],e['status'],e['msg']) for e in events.snapshot(folder)
                                               if e['status'] in ('fallback','failed','waiting-claude','blocked')])
                    self.assertEqual(cli.main(['run','single-story','--stages','outline','script','voicedir','direct'],
                                              self.root),0)
            finally:
                server.shutdown()
                server_thread.join()
        names = ['outline','script','voice','direct']
        self.assertEqual(seen,[(stage,'/v1/chat/completions','Bearer' + ' test-loopback-secret',True,'demo') for stage in names])
        board = model.read(folder/'storyboard.json')
        beat = board['scenes'][0]['beats'][0]
        self.assertEqual((board['title'],beat['sub']['zh'],beat['voice']['speed'],beat['face']['eye']),
                         (OUTLINE['title'],SCRIPT['beats'][0]['zh'],.96,'left'))
        self.assertEqual(beat['_src']['face.eye'],'openai')
        self.assertEqual(len([e for e in events.snapshot(folder) if e['stage']=='direct' and e['status']=='rejected']),2)
