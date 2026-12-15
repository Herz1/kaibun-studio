from contextlib import ExitStack, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from kbs import cli
from kbs.agents import claude_director as claude, contracts, gemini_agy as agy, prompts, retry
from kbs.agents.providers import runtime as providers
from kbs.pipeline import events, runner, workflow
from kbs.sb import model
from kbs.test_kbs_m2 import OUTLINE, SCRIPT


DIRECT=dict(summary='A quiet beat',ops=[],notes=dict(forWriter=[],forVoice=[],assetRequests=[]))


class RuntimeHardening(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.folder=model.directory('m21-runtime',self.root)
        board=model.new(self.folder.name)
        board['scenes']=[
            dict(id='s01',title='Room',beats=[dict(id='b01',speaker='mano',sub={'ja':'はい。','zh':'是。'})]),
            dict(id='s02',title='Hall',beats=[dict(id='b02',speaker='mano',sub={'ja':'そう。','zh':'对。'})])]
        runner.initialize(self.folder,board,{})
        templates=self.root/'prompts'
        templates.mkdir()
        for stage in ('outline','script','voice','direct'):
            (templates/(stage+'.md')).write_text(f'Fixture {stage} {{{{scene.id}}}}',encoding='utf-8')
        self.templates=templates
        context=ExitStack()
        self.addCleanup(context.close)
        context.enter_context(patch.object(prompts,'DIRECTORY',templates))
        context.enter_context(patch.object(prompts.director_tools,'plans',return_value=[]))
        context.enter_context(patch.object(claude,'discover',return_value=self.root/'claude.exe'))
        context.enter_context(patch.dict('os.environ',{'NO_PROXY':'127.0.0.1,localhost'},clear=True))

    def states(self, sid='s01'):
        return runner.state_of(self.folder)['scenes'][sid]

    def call_direct(self, force=False):
        args=['run',self.folder.name,'--scene','s01','--stages','direct']
        if force:
            args.append('--force')
        with redirect_stdout(StringIO()):
            self.assertEqual(cli.main(args,self.root),0)

    def test_prompt_and_contract_changes_defer_direct(self):
        with patch.object(providers,'complete',return_value=DIRECT) as call:
            self.call_direct()
            first=self.states()['direct']['key']
            self.call_direct()
            self.assertEqual(call.call_count,1)
            (self.templates/'direct.md').write_text('Revised {{scene.id}}',encoding='utf-8')
            self.assertEqual(runner.summary(self.folder)['outdated'],1)
            self.call_direct()
            self.assertEqual(self.states()['direct']['status'],'outdated')
            self.assertEqual(self.states()['direct']['key'],first)
            schema=contracts.schema('direct')
            with patch.object(contracts,'schema',return_value={**schema,'description':'Updated contract'}):
                self.call_direct()
            self.assertEqual(self.states()['direct']['key'],first)
            self.assertEqual(call.call_count,1)
            self.assertNotIn('direct',self.states('s02'))

    def test_force_calls_provider_and_keeps_previous_cache(self):
        with patch.object(providers,'complete',return_value=DIRECT) as call:
            self.call_direct()
            cache=self.folder/'agents/direct'
            original=next(cache.glob('*.json'))
            original_bytes=original.read_bytes()
            self.call_direct(force=True)
            self.call_direct()
            self.assertEqual(call.call_count,2)
        self.assertEqual(original.read_bytes(),original_bytes)
        self.assertEqual(len(list(cache.glob('*.json'))),2)

    def test_other_ai_stages_are_deferred_after_their_prompt_changes(self):
        folder=workflow.create(self.root,dict(id='m21-author',idea='Test versioning',cast=['mano']))
        answers={'outline':OUTLINE,'script':SCRIPT,'voice':dict(beats=[])}
        calls=[]

        def fake_agy(_folder,stage,_prompt,_key,_scope,_chain):
            calls.append(stage)
            return answers[stage]

        with patch.object(providers,'complete',side_effect=fake_agy):
            runner.run(folder,stages=['outline'])
            runner.run(folder,{'scene':'s01'},['script','voicedir'])
            before=model.select(model.read(folder/'storyboard.json')['scenes'],'s01')
            for stage,template in [('outline','outline'),('voicedir','voice'),('script','script')]:
                (self.templates/(template+'.md')).write_text('Revised '+template,encoding='utf-8')
                self.assertGreaterEqual(runner.summary(folder)['outdated'],1)
                runner.run(folder,{'scene':'s01'} if stage!='outline' else {},[stage])

        self.assertEqual(calls,['outline','script','voice'])
        after=model.select(model.read(folder/'storyboard.json')['scenes'],'s01')
        self.assertEqual([b['id'] for b in before['beats']],[b['id'] for b in after['beats']])

    def test_malformed_direct_op_does_not_stop_other_ops(self):
        ops=[
            dict(op='set',path='scenes/s01/beats/b01/timing/post',reason='missing value'),
            dict(op='set',path='scenes/s01/beats/b01/face/eye',value='left',reason='look at listener'),
        ]
        with patch.object(providers,'complete',return_value={**DIRECT,'ops':ops}):
            self.call_direct()
        beat=model.read(self.folder/'storyboard.json')['scenes'][0]['beats'][0]
        self.assertEqual(beat['face']['eye'],'left')
        self.assertTrue(any(e['status']=='rejected' and '缺少 value' in e['msg'] for e in events.since(self.folder)))

    def test_agy_empty_conversation_is_retried_from_detached_log(self):
        base=self.root/'agy-host'
        runs=base/'data/runs'
        jobs=[]

        def command(script,*args):
            if script=='agy-run.mjs':
                identity=f'job-{len(jobs)+1}'
                jobs.append(identity)
                out=runs/identity
                out.mkdir(parents=True)
                if len(jobs)==1:
                    (out/'agy.log').write_text('error: failed to start conversation: backend returned an empty conversation id',encoding='utf-8')
                else:
                    (out/'last.md').write_text('```json\n'+json.dumps(DIRECT)+'\n```',encoding='utf-8')
                return 'launched agy job '+identity
            if args[:2]==('wait','job-1'):
                raise RuntimeError('detached job failed')
            return ''

        with patch.object(agy,'home',return_value=base), patch.object(agy,'command',side_effect=command), patch.object(retry,'wait') as wait:
            value=agy.call(self.folder,'direct','write','local prompt','agy-test',{'scene':'s01'})
        self.assertEqual(value,DIRECT)
        self.assertEqual(len(jobs),2)
        wait.assert_called_once_with(20)
        notice=next(e for e in events.since(self.folder) if e['status']=='retry')
        self.assertIn('empty conversation id',notice['msg'])

    def test_agy_does_not_retry_429(self):
        with patch.object(agy,'command',side_effect=RuntimeError('HTTP 429 during account switch')) as command, patch.object(retry,'wait') as wait:
            with self.assertRaisesRegex(RuntimeError,'429'):
                agy.call(self.folder,'script','write','local prompt','quota-test',{'scene':'s01'})
        command.assert_called_once()
        wait.assert_not_called()

    def test_claude_usage_limit_is_logged_and_falls_through(self):
        failed=subprocess.CompletedProcess([],1,'diagnostic stdout','Rate limit reached')
        with patch.dict('os.environ',ANTHROPIC_API_KEY='mock-secret-key'), patch.object(claude.subprocess,'run',return_value=failed) as run, \
                patch.object(claude,'messages',return_value=(DIRECT,None)) as messages, patch.object(retry,'wait') as wait:
            result=runner.run(self.folder,{'scene':'s01'},['direct'],run_id='usage-run')
        self.assertEqual(result['failed'],0)
        run.assert_called_once()
        messages.assert_called_once()
        wait.assert_not_called()
        log=events.since(self.folder)
        self.assertFalse(any(e['status']=='retry' for e in log))
        self.assertTrue(any(e['status']=='fallback' and 'usage limit' in e['msg'] for e in log))
        saved=(self.folder/'runs/errors/usage-run-direct-s01.txt').read_text('utf-8')
        for value in ('Traceback','diagnostic stdout','Rate limit reached'):
            self.assertIn(value,saved)

    def test_claude_transient_exits_back_off_then_succeed(self):
        failure=subprocess.CompletedProcess([],1,'','Service unavailable')
        success=subprocess.CompletedProcess([],0,json.dumps({'structured_output':DIRECT}),'')
        with patch.object(claude.subprocess,'run',side_effect=[failure]*3+[success]) as run, patch.object(retry,'wait') as wait:
            result=runner.run(self.folder,{'scene':'s01'},['direct'],run_id='retry-run')
        self.assertEqual(result['failed'],0)
        self.assertEqual(run.call_count,4)
        self.assertEqual([item.args[0] for item in wait.call_args_list],[20,60,180])
        self.assertEqual(sum(e['status']=='retry' for e in events.since(self.folder)),3)
        usage=model.read(self.folder/'runs/claude-usage.json')
        self.assertEqual([row['status'] for row in usage],['failed','failed','failed','done'])

    def test_claude_schema_exit_is_not_retried(self):
        failure=subprocess.CompletedProcess([],1,'','JSON schema validation failed')
        with patch.object(claude.subprocess,'run',return_value=failure) as run, patch.object(retry,'wait') as wait:
            runner.run(self.folder,{'scene':'s01'},['direct'],run_id='schema-run')
        run.assert_called_once()
        wait.assert_not_called()
        self.assertEqual(self.states()['direct']['status'],'waiting-claude')

    def test_stage_exception_writes_full_redacted_traceback_and_short_event(self):
        reason='provider unavailable test@example.invalid mock-secret-key '+('x'*240)
        with patch.object(workflow,'proposal',side_effect=RuntimeError(reason)), patch.dict('os.environ',ANTHROPIC_API_KEY='mock-secret-key'):
            result=runner.run(self.folder,{'scene':'s01'},['direct'],run_id='trace-run')
        self.assertEqual(result['failed'],1)
        path=self.folder/'runs/errors/trace-run-direct-s01.txt'
        trace=path.read_text('utf-8')
        self.assertIn('Traceback (most recent call last):',trace)
        self.assertIn('RuntimeError: provider unavailable',trace)
        self.assertIn('x'*240,trace)
        for value in ('test@example.invalid','mock-secret-key'):
            self.assertNotIn(value,trace)
        failure=next(e for e in events.since(self.folder) if e['stage']=='direct' and e['status']=='failed')
        self.assertTrue(failure['msg'].startswith('RuntimeError: provider unavailable'))
        self.assertEqual(len(failure['msg']),200)
