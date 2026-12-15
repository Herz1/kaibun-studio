from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from kbs import api,cli,router
from kbs.agents import claude_director,contracts
from kbs.pipeline import ai_state,events,graph,runner,workflow
from kbs.sb import model,patch as board_patch
from kbs.test_kbs_m2 import DIRECT,OUTLINE,SCRIPT


class StalePolicy(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.folder=model.directory('m24-policy',self.root)
        self.board=model.new(self.folder.name)
        self.board['scenes']=[dict(id='s01',title='Scene',beats=[
            dict(id='b01',speaker='mano',sub={'ja':'はい。','zh':'好。'},_src={'sub':'gemini'}),
            dict(id='b02',speaker='mano',sub={'ja':'いいえ。','zh':'不是。'},_src={'sub':'gemini'}),
        ])]
        runner.initialize(self.folder,self.board,{})
        model.write(self.folder/'brief.json',dict(idea='A story',cast=['mano']))
        model.write(self.folder/'outline.json',OUTLINE)
        ask=patch.object(contracts,'ask',side_effect=lambda _folder,stage,*args,**kwargs: {
            'direct':DIRECT,'script':SCRIPT,'outline':OUTLINE,'voice':dict(beats=[])}[stage])
        self.ask=ask.start()
        self.addCleanup(ask.stop)
        render=patch.object(workflow.prompts,'render',return_value='offline prompt')
        render.start()
        self.addCleanup(render.stop)

    def edit(self,path,value=None,*,op='set',by='human'):
        change=dict(by=by,reason='Fixture edit',ops=[dict(op=op,path=path,value=value)])
        self.assertEqual(board_patch.apply_patch(self.folder,change)['rejected'],[])

    def stages(self):
        return api.request('GET','production',{'id':self.folder.name},self.root)['sceneStages']

    def test_model_upgrade_is_outdated_and_api_force_is_scoped(self):
        runner.run(self.folder,{'scene':'s01'},['direct'])
        previous=self.stages()['s01']['direct']
        with patch.object(claude_director,'CLI_MODEL','new-opus'):
            self.assertEqual(self.stages()['s01']['direct']['status'],'outdated')
            runner.run(self.folder,{'scene':'s01'},['direct'])
            self.assertEqual(self.ask.call_count,1)
            entries=[e for e in events.since(self.folder) if e['status']=='outdated']
            self.assertEqual([(e['scope'],e['msg']) for e in entries],
                             [({'scene':'s01'},graph.OUTDATED_MESSAGE)])
            def inline_thread(*,target,daemon):
                return type('InlineThread',(),{'start':staticmethod(target)})()
            with patch.object(api.threading,'Thread',side_effect=inline_thread):
                api.request('POST','run',{'id':self.folder.name,'scope':{'scene':'s01'},
                                         'stages':['direct'],'force':True},self.root)
            self.assertEqual(self.ask.call_count,2)
            self.assertTrue(self.ask.call_args.kwargs['force'])
            current=self.stages()['s01']['direct']
            self.assertEqual(current['status'],'done')
            self.assertEqual(current['inputKey'],previous['inputKey'])
            self.assertNotEqual(current['version'],previous['version'])

    def test_creative_inputs_auto_rerun_even_if_model_is_outdated(self):
        scope={'scene':'s01'}
        runner.run(self.folder,scope,['direct'])
        original=self.stages()['s01']['direct']['inputKey']
        self.edit('scenes/s01/beats/b01/sub/zh','是这样。',by='gemini')
        with patch.object(claude_director,'CLI_MODEL','new-opus'):
            plan=runner.run(self.folder,scope,['direct'],dry_run=True)
            self.assertEqual(plan['plan'],[dict(stage='direct',scope=scope,reason='创作输入已变')])
            runner.run(self.folder,scope,['direct'])
        self.assertEqual(self.ask.call_count,2)
        self.assertNotEqual(self.stages()['s01']['direct']['inputKey'],original)

    def test_human_edit_without_lock_and_lock_only_both_protect_creative_work(self):
        scope={'scene':'s01'}
        runner.run(self.folder,stages=['outline','script'])
        self.edit('autoLockHuman',False)
        self.edit('scenes/s01/beats/b01/sub/zh','手改字幕')
        before=(self.folder/'storyboard.json').read_bytes()
        plan=runner.run(self.folder,stages=['outline','script'],dry_run=True)
        self.assertEqual({row['stage'] for row in plan['deferred']},{'outline','script'})
        for _ in range(2):
            runner.run(self.folder,stages=['outline','script'])
        self.assertEqual(self.ask.call_count,2)
        self.assertEqual((self.folder/'storyboard.json').read_bytes(),before)
        tickets=router.tickets(self.folder,True)
        self.assertEqual({(t['stage'],t['status']) for t in tickets},{('outline','waiting-user'),('script','waiting-user')})
        self.assertEqual(self.stages()['s01']['script']['status'],'stale')
        script=next(t for t in tickets if t['stage']=='script')
        with patch.object(router,'background',side_effect=lambda fn,*args: fn(*args)):
            router.resolve(self.folder,script['id'],'accept')
        self.assertEqual(self.ask.call_count,3)
        self.assertEqual(model.select(router.tickets(self.folder),script['id'])['status'],'applied')
        self.edit('scenes/s01/beats/b02/sub/ja',op='lock')
        runner.run(self.folder,scope,['script'])
        self.assertEqual(self.ask.call_count,3)
        self.assertEqual(self.stages()['s01']['script']['status'],'stale')

    def test_pre_m21_load_and_dry_run_are_read_only(self):
        state=runner.state_of(self.folder)
        stage_names=('script','voicedir','direct')
        state['scenes']['s01'].update({stage:{'status':'done','key':'a'*40} for stage in stage_names})
        state['scenes']['production']={'outline':{'status':'done','key':'b'*40}}
        for bid,status in [('b01','done'),('b02','blocked')]:
            state['beats'][bid]['voice']['status']=status
        model.write(self.folder/'state.json',state)
        model.write(self.folder/'takes/measured.json',{'b01':{'audio':'mock.wav'}})
        files=lambda:{p.relative_to(self.root):p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        before=files()
        self.assertEqual({self.stages()['s01'][s]['status'] for s in stage_names},{'done'})
        out=StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli.main(['run',self.folder.name,'--dry-run'],self.root),0)
        result=json.loads(out.getvalue())
        self.assertEqual(result['migratedStages'],4)
        self.assertFalse({r['stage'] for r in result['plan']}&graph.AI_CONTRACTS.keys())
        self.assertEqual([r for r in result['plan'] if r['stage']=='voice'],
                         [dict(stage='voice',scope={'scene':'s01','beat':'b02'},reason='blocked')])
        self.assertEqual(before,files())
        self.assertEqual(self.ask.call_count,0)
        self.assertEqual(workflow.migrate_stages(self.folder),4)
        self.assertEqual(workflow.migrate_stages(self.folder),0)

    def test_edit_adopts_legacy_baseline_before_mutation(self):
        state=runner.state_of(self.folder)
        state['scenes']['s01']['script']={'status':'done','key':'a'*40}
        model.write(self.folder/'state.json',state)
        self.edit('scenes/s01/beats/b01/sub/zh','已手改')
        runner.run(self.folder,{'scene':'s01'},['script'])
        self.assertEqual(self.stages()['s01']['script']['status'],'stale')
        self.assertEqual(self.ask.call_count,0)

    def test_scoped_version_change_inherits_completed_scene(self):
        runner.run(self.folder,{'scene':'s01'},['direct'])
        scope=ai_state.scene_scope('s01',['b01'])
        with patch.object(claude_director,'CLI_MODEL','new-opus'):
            plan=runner.run(self.folder,scope,['direct'],dry_run=True)
            self.assertEqual(plan['plan'],[])
            self.assertEqual(plan['deferred'][0]['status'],'outdated')
            runner.run(self.folder,scope,['direct'])
        self.assertEqual(self.ask.call_count,1)

    def test_in_flight_script_result_cannot_overwrite_new_human_edit(self):
        runner.run(self.folder,{'scene':'s01'},['script'])
        self.edit('autoLockHuman',False)
        def respond(*args,**kwargs):
            self.edit('scenes/s01/beats/b01/sub/zh','请求期间的人工修改')
            return SCRIPT
        self.ask.side_effect=respond
        runner.run(self.folder,{'scene':'s01'},['script'],force=True)
        after=model.read(self.folder/'storyboard.json')
        self.assertEqual(after['scenes'][0]['beats'][0]['sub']['zh'],'请求期间的人工修改')
        self.assertEqual(self.stages()['s01']['script']['status'],'stale')
