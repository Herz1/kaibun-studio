from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from kbs import api, cli
from kbs.agents import claude_director, contracts
from kbs.agents.providers import config, runtime, session
from kbs.pipeline import ai_state, events, graph, runner, workflow
from kbs.sb import model, patch as board_patch
from kbs.test_kbs_m2 import DIRECT, OUTLINE


class Routing(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = model.directory('m31-routing',self.root)
        board = model.new(self.folder.name)
        board['scenes'] = [dict(id='s01',title='Scene',beats=[
            dict(id='b01',speaker='mano',sub={'ja':'はい。','zh':'是。'})])]
        runner.initialize(self.folder,board,{})
        self.scope = {'scene':'s01'}

    def edit(self,path,value,reason='设置'):
        return board_patch.apply_patch(self.folder,dict(by='human',reason=reason,
            ops=[dict(op='set',path=path,value=value)]))

    def cli(self,args):
        buf = StringIO()
        with redirect_stdout(buf):
            self.assertEqual(cli.main(args,self.root),0)
        return json.loads(buf.getvalue())

    def view(self):
        return api.request('GET','production',{'id':self.folder.name},self.root)

    def test_trio_single_and_explicit_routes(self):
        self.assertEqual(config.effective(self.root),config.TRIO)
        self.assertEqual(config.TRIO['direct'],('claude-cli','anthropic-api','session','agy','gemini-api'))
        model.write(self.root/'kbs-agents.json','single:gemini-api')
        self.assertEqual(config.primary(self.root),dict.fromkeys(config.ROLES,'gemini-api'))
        explicit = dict.fromkeys(config.ROLES,['claude-cli','anthropic-api'])
        result = self.cli(['agents',self.folder.name,'--set',json.dumps(explicit)])
        self.assertEqual(result['agents'],dict.fromkeys(config.ROLES,'claude-cli'))
        self.assertEqual(result['routes']['outline'],['claude-cli','anthropic-api','session'])
        self.assertEqual(set(result['providers']),set(config.PROVIDERS))
        self.assertEqual(self.view()['agents'],result['agents'])
        self.assertEqual(self.cli(['agents',self.folder.name,'--set','inherit'])['agents'],config.primary(self.root))
        with self.assertRaises(ValueError):
            config.routes(dict.fromkeys(config.ROLES,['agy','agy']))
        with self.assertRaises(ValueError):
            config.routes('single:unknown')

    def test_explicit_fallback_order(self):
        workflow.set_agents(self.folder,dict.fromkeys(config.ROLES,['claude-cli','gemini-api','anthropic-api']))
        with patch.object(runtime,'availability',return_value=(True,'configured')), \
             patch.object(runtime,'complete_provider',side_effect=[ValueError('bad'),DIRECT]) as provider:
            self.assertEqual(runtime.complete(self.folder,'direct','prompt','key',self.scope),DIRECT)
        self.assertEqual([c.args[1] for c in provider.call_args_list],['claude-cli','gemini-api'])

    def test_single_missing_claude_queues_direct_and_accepts_only_contract_answer(self):
        workflow.set_agents(self.folder,'single:claude-cli')
        with patch.object(claude_director,'discover',return_value=None), \
             patch.object(runtime,'complete_provider',side_effect=AssertionError('unexpected provider')) as invoke:
            runner.run(self.folder,self.scope,['direct'])
            waiting = session.queue(self.folder)
            self.assertEqual(len(waiting),1)
            task = waiting[0]
            self.assertEqual(task['stage'],'direct')
            self.assertEqual(task['scope'],self.scope)
            with self.assertRaisesRegex(ValueError,'不允许转交'):
                session.answer(self.folder,task['id'],{'delegate':'gemini'})
            with self.assertRaises(ValueError):
                session.answer(self.folder,task['id'],{'unrelated':True})
            session.answer(self.folder,task['id'],DIRECT)
            runner.run(self.folder,self.scope,['direct'])
        self.assertEqual(self.view()['sceneStages']['s01']['direct']['status'],'done')
        invoke.assert_not_called()

    def test_outline_queue_resumes_with_outline_contract(self):
        folder = workflow.create(self.root,dict(id='m31-outline',idea='Lost card',agents='single:claude-cli'))
        with patch.object(claude_director,'discover',return_value=None), \
             patch.object(runtime,'complete_provider',side_effect=AssertionError('unexpected provider')):
            result = runner.run(folder,stages=['outline'])
            self.assertEqual(result['blocked'],1)
            task, = session.queue(folder)
            self.assertEqual((task['stage'],task['scope']),('outline',{'scene':'production'}))
            session.answer(folder,task['id'],OUTLINE)
            runner.run(folder,stages=['outline'])
        self.assertEqual(model.read(folder/'outline.json'),OUTLINE)

    def test_mapping_changes_only_stage_version_and_does_not_auto_run(self):
        with patch.object(contracts,'ask',return_value=DIRECT) as ask:
            runner.run(self.folder,self.scope,['direct'])
            previous = self.view()['sceneStages']['s01']['direct']
            api.request('POST','agents',{'id':self.folder.name,'set':'single:gemini-api'},self.root)
            current = self.view()['sceneStages']['s01']['direct']
            self.assertEqual(current['inputKey'],previous['inputKey'])
            self.assertEqual(current['status'],'outdated')
            plan = runner.run(self.folder,self.scope,['direct'],dry_run=True)
            self.assertEqual(plan['plan'],[])
            self.assertEqual(plan['deferred'][0]['status'],'outdated')
            runner.run(self.folder,self.scope,['direct'])
            self.assertEqual(ask.call_count,1)
            runner.run(self.folder,self.scope,['direct'],force=True)
            self.assertEqual(ask.call_args.kwargs['chain'],('gemini-api','session'))
            self.assertEqual(ask.call_count,2)
        self.assertNotEqual(self.view()['sceneStages']['s01']['direct']['version'],previous['version'])

    def test_mode_toggle_keeps_scene_and_beat_direct_keys(self):
        with patch.object(contracts,'ask',return_value=DIRECT) as ask:
            runner.run(self.folder,self.scope,['direct'])
            before = self.view()['sceneStages']['s01']['direct']
            for mode in ('auto','semi'):
                result = self.edit('mode',mode,'切换制作模式')
                self.assertEqual(result['stale'],[])
                self.assertEqual(runner.run(self.folder,self.scope,['direct'],dry_run=True)['plan'],[])
                self.assertEqual(self.view()['sceneStages']['s01']['direct'],before)
            self.assertEqual(ask.call_count,1)

    def test_legacy_mode_stale_migrates_without_hiding_creative_changes(self):
        original = ai_state.context(self.folder)
        old_key = graph.ai_inputs('direct',*original,self.scope,legacy_mode=True)
        scope = {'scene':'s01','beat':'b01'}
        version = contracts.version('direct')
        self.edit('mode','auto','切换制作模式')
        sb = model.read(self.folder/'storyboard.json')
        state = runner.state_of(self.folder)
        state['scenes']['s01']['direct'] = dict(status='stale',key=old_key,inputKey=old_key,version=version)
        script = graph.inventory(sb)['s01','b01']['script']
        state['beats']['b01']['direct'] = dict(status='stale',key=graph.digest('auto',script))
        model.write(self.folder/'state.json',state)
        events.emit(self.folder,scope,'direct','done','已确认')
        events.emit(self.folder,scope,'direct','stale','分镜输入已变更')
        events.emit(self.folder,{},'patch','done','切换制作模式','human')
        view = self.view()
        self.assertEqual(view['stages']['b01']['direct'],'done')
        self.assertEqual(view['sceneStages']['s01']['direct']['status'],'done')
        self.assertEqual(runner.run(self.folder,self.scope,['direct'],dry_run=True)['plan'],[])
        self.edit('scenes/s01/beats/b01/sub/zh','变更句子')
        plan = runner.run(self.folder,self.scope,['direct'],dry_run=True)
        self.assertEqual(plan['plan'],[dict(stage='direct',scope=self.scope,reason='创作输入已变')])
