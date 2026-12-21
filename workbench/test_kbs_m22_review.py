from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from kbs import api, assets
from kbs.agents import claude_director, gemini_agy, retry
from kbs.pipeline import diagnostics, events, runner, workflow
from kbs.sb import model, patch as board_patch


class ReviewFindings(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.folder=model.directory('review',self.root)
        board=model.new('review')
        board['scenes']=[
            dict(id='s01',title='Room',beats=[dict(id='b01',speaker='mano',sub={'ja':'はい。','zh':'是。'})]),
            dict(id='s02',title='Hall',beats=[dict(id='b02',speaker='hiori',sub={'ja':'そう。','zh':'对。'})]),
        ]
        runner.initialize(self.folder,board,{})

    def apply(self,*ops):
        return board_patch.apply_patch(self.folder,dict(by='claude',reason='Review',ops=list(ops)))

    def set(self,path,value):
        return dict(op='set',path='scenes/s01/'+path,value=value)

    def test_compile_candidate_failure_rolls_back_only_that_op(self):
        stage=[dict(who=who,do='show') for who in ('mano','hiori','meguru','kaho','juri')]
        with patch.object(board_patch,'compile_candidate',wraps=board_patch.compile_candidate) as compile_:
            result=self.apply(self.set('beats/b01/act/stage',stage), self.set('beats/b01/timing/post',1.2))
        self.assertEqual(compile_.call_count,2)
        self.assertEqual(len(result['applied']),1)
        self.assertIn('最多同时显示四位角色',result['rejected'][0]['reason'])
        final=model.read(self.folder/'storyboard.json')['scenes'][0]['beats'][0]
        self.assertNotIn('act',final)
        self.assertEqual(final['timing']['post'],1.2)

    def test_invalid_asset_ops_do_not_submit_requests(self):
        bad=[
            self.set('set/background',''),
            self.set('beats/b01/sfx',[{'id':' ','at':'start'}]),
            self.set('beats/b01/sfx',[{'id':'missing'},{'id':' '}]),
            self.set('beats/b01/sfx',[{'id':'missing-sound','at':'soon'}]),
            dict(op='insert_beat',scene='s01',value={'speaker':'mano','sfx':[{'id':'no-sfx'}]}),
        ]
        valid=self.set('beats/b01/timing/post',1.25)
        mixed=self.apply(*bad,valid)
        self.assertEqual(len(mixed['applied']),1)
        self.assertEqual(len(mixed['rejected']),5)
        self.assertEqual(mixed['notes']['assetRequests'],[])
        self.assertFalse((self.root/'library/requests.jsonl').exists())
        missing=self.set('set/background','missing-background')
        only=self.apply(missing)
        self.assertEqual(only['notes']['assetRequests'][0]['want'],'missing-background')
        self.assertFalse((self.root/'library/requests.jsonl').exists())
        self.assertEqual(len(self.apply(missing,valid)['applied']),1)
        self.assertEqual(assets.requests(self.root)[0]['want'],'missing-background')

    def test_cue_time_and_duration_ranges(self):
        for op in [
            self.set('beats/b01/face/cues',[dict(at=t,note='range')])
            for t in (-1,'t:-1','t:inf','NaN',float('inf'))
        ]+[
            self.set('beats/b01/sfx',[dict(stop=1,at=-.01)]),
            self.set('beats/b01/sfx',[dict(stop=0)]),
            self.set('beats/b01/act/stage',[dict(who='mano',do='show',at='t:-1')]),
            self.set('beats/b01/sub/pages',[dict(zh='好。',at='-1')]),
            self.set('music/drops',[dict(lineId='b01',duration=2,offset=-.1)]),
            self.set('music/drops',[dict(lineId='b01',duration=2,fadeOut=-.1)]),
        ]:
            with self.subTest(op=op):
                self.assertEqual(len(self.apply(op)['rejected']),1)
        ok=self.apply(self.set('beats/b01/face/cues',[dict(at='t:0',note='range')]),
                      self.set('music/drops',[dict(lineId='b01',duration=2,offset=0,fadeOut=0)]))
        self.assertFalse(ok['rejected'])

    def test_voice_takes_accepts_one_through_eight_on_cast_and_beats(self):
        board=model.read(self.folder/'storyboard.json')
        cast=board['cast'].setdefault('mano',{})
        beat=board['scenes'][0]['beats'][0]
        for target in (cast,beat):
            for takes in (0,1,8,9):
                with self.subTest(cast=target is cast,takes=takes):
                    target['voice']={'takes':takes}
                    if takes in (1,8):
                        model.validate(board)
                    else:
                        with self.assertRaises(ValueError):
                            model.validate(board)
            target.pop('voice')

    def test_redaction_of_headers_and_env_only_secrets(self):
        first=self.root/'env-one'
        second=self.root/'env-two'
        first.mkdir()
        second.mkdir()
        fish='dotenv-fish-value'
        variable = 'FISH_AUDIO_API_KEY'
        (second/'.env').write_text(f'export {variable}="{fish}" # comment\n',encoding='utf-8')
        headers=[
            'Authorization: Basic Tk90UmVhbA==',
            'authorization: Token mock-opaque',
            '"Authorization": "Bearer' + ' mock-bearer"',
            "'Proxy-Authorization': 'ApiKey mock-proxy'",
            'Authorization: Digest username="client", response="mock-digest"',
        ]
        tokens=[fish,'tk-mock-2','environment-secret','sk-'+'X'*20,'AIza'+'A'*33,'unit@example.com']
        payload='\n'.join([*headers,*tokens])
        with patch.object(diagnostics,'ROOT',first),patch.object(diagnostics,'SOURCE',second),\
                patch.dict('os.environ',{'USER_TOKEN_VALUE':'tk-mock-2','EXTRA_SECRET':'environment-secret'},clear=True):
            exc=RuntimeError(payload)
            diagnostics.record(self.folder,'voice',{'scene':'s01'},exc)
            diagnostics.record(self.folder,'run',{},exc)
        [path]=(self.folder/'runs/errors').glob('*.txt')
        saved=path.read_text('utf-8')
        for value in [*tokens,'Tk90UmVhbA==','mock-opaque','mock-bearer','mock-proxy','mock-digest']:
            self.assertNotIn(value,saved)
        self.assertIn('Proxy-Authorization',saved)
        self.assertIn('[redacted]',saved)

    def test_agy_classification_uses_last_failure_and_status_context(self):
        for log,want in (
            ('fetched 502 bytes\nerror: invalid configuration',False),
            ('HTTP 429\nerror: empty conversation id',True),
            ('HTTP 503\ninvalid configuration',False),
            ('network error\nHTTP/2 429 Too Many Requests',False),
            ('attempt 429\nfailed to connect: HTTP 503',True),
            ('error: unexpected line 500',False),
            ('Status code: 502',True),
            ('info: network output\nPermissionError: access denied',False),
        ):
            with self.subTest(log=log):
                self.assertEqual(gemini_agy.transient(gemini_agy.JobFailure(log)),want)

    def test_redaction_uses_secret_name_boundaries_minimum_length_and_malformed_dotenv(self):
        (self.root/'.env').write_text(
            'export FISH_TOKEN="  example-unclosed\nDOTENV_SECRET=short\nDOTENV_TOKENS=ordinary-file-value\n',
            encoding='utf-8')
        config={'TOKENIZERS_PARALLELISM':'ordinary-parallelism','MAX_TOKENS':'ordinary-budget',
                'TOKEN':'exactly8','PREFIX_SECRET_SUFFIX':'sample-env-secret','APP_API_KEY':'shorter'}
        with patch.object(diagnostics,'ROOT',self.root),patch.object(diagnostics,'SOURCE',self.root/'source'),\
                patch.dict('os.environ',config,clear=True):
            payload=' '.join([*config.values(),'example-unclosed','short','ordinary-file-value'])
            self.assertEqual(diagnostics.redact(payload),
                'ordinary-parallelism ordinary-budget [redacted] [redacted] shorter [redacted] short ordinary-file-value')

    def test_agy_classifies_trailing_json_and_ignores_node_and_punctuation_trailers(self):
        quota='{"error": {\n "code": 429,\n "message": "limit",\n "a": 1,\n "b": 2,\n "c": 3,\n "d": 4\n}}'
        for log,quota_expected,retry_expected in (
            (quota+',\n___\n...\nNode.js v22.14.0',True,False),
            ('{"status": "RESOURCE_EXHAUSTED"}\n]\n',True,False),
            ('HTTP 429\n{"error":{"code":503,"message":"busy"}}\n...\nNode.js v22.14.0',False,True),
            ('Error: fetch failed\n    at call (mock.js:1:1)\n);\nNode.js v22.14.0',False,True),
            ('Error: HTTP 502\n  upstream refused the request\n}\nNode.js v22.14.0',False,True),
            ('Error: malformed configuration\n...\nNode.js v22.14.0',False,False),
        ):
            with self.subTest(log=log):
                failure=gemini_agy.JobFailure(log)
                self.assertEqual(bool(gemini_agy.QUOTA.search(failure.cause)),quota_expected)
                self.assertEqual(gemini_agy.transient(failure),retry_expected)
                self.assertNotIn('Node.js',failure.cause)

    def test_actual_agy_retry_exhaustion_records_each_exception_once(self):
        def job(*args):
            raise gemini_agy.JobFailure('starting request on PID 501\nerror: empty conversation id')
        def proposal(folder,stage,sid,*args,**kw):
            return gemini_agy.call(folder,stage,'write','prompt','key',{'scene':sid})
        with patch.object(gemini_agy,'job',side_effect=job) as provider,patch.object(retry,'wait') as wait,\
                patch.object(workflow,'proposal',side_effect=proposal):
            result=runner.run(self.folder,{'scene':'s01'},['direct'],run_id='retry-agy')
        self.assertEqual(result['failed'],1)
        self.assertEqual(provider.call_count,4)
        self.assertEqual([c.args[0] for c in wait.call_args_list],[20,60,180])
        self.assertEqual(sum(e['status']=='retry' for e in events.since(self.folder)),3)
        saved=(self.folder/'runs/errors/retry-agy-direct-s01.txt').read_text('utf-8')
        self.assertEqual(saved.count('Traceback (most recent call last):'),4)
        self.assertEqual(len(list((self.folder/'runs/errors').glob('*.txt'))),1)

    def test_claude_only_explicit_limit_phrases(self):
        status=subprocess.CompletedProcess([],1,'','')
        for detail in ('Usage: claude [options]','max retry limit','connection limit'):
            with self.subTest(detail=detail):
                self.assertTrue(claude_director.CLIError(status,detail).retryable)
        for detail in ('Rate limit reached',"You've hit your limit", 'Usage limit exceeded'):
            self.assertFalse(claude_director.CLIError(status,detail).retryable)

    def test_api_launch_single_scene_ai_force_reexecutes(self):
        change=dict(by='claude',reason='force test',ops=[])
        with patch.object(workflow,'proposal',return_value=(change,{})) as proposal,\
                patch.object(api.threading,'Thread',side_effect=lambda target,daemon:SimpleNamespace(start=target)):
            body=dict(id='review',scope={'scene':'s01'},stages=['direct'])
            first=api.request('POST','run',body,self.root)
            second=api.request('POST','run',{**body,'force':True},self.root)
        self.assertNotEqual(first['runId'],second['runId'])
        self.assertEqual([c.args[2] for c in proposal.call_args_list],['s01','s01'])
        self.assertTrue(proposal.call_args.kwargs['force'])
        self.assertNotIn('direct',runner.state_of(self.folder)['scenes']['s02'])
