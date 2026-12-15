from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from kbs import api,cli,router
from kbs.agents import contracts
from kbs.pipeline import events,runner,workflow
from kbs.sb import model,patch as board_patch
from kbs.test_kbs_m2 import DIRECT


class NotesAndTags(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.folder=model.directory('m24-notes',self.root)
        board=model.new(self.folder.name)
        board['silenceWindow']=0
        board['scenes']=[dict(id='s01',title='Scene',beats=[
            dict(id='b01',speaker='mano',sub={'ja':'はい。そうです。行きます。','zh':'是。确实。出发。'})])]
        runner.initialize(self.folder,board,{})
        self.scene={'scene':'s01'}
        self.beat={**self.scene,'beat':'b01'}
        self.args={'id':self.folder.name}
        events.emit(self.folder,self.scene,'gate','playable','Fixture can play')

    def gate(self):
        return runner.summary(self.folder)['release']['s01']['status']

    def test_ordinary_notes_are_listed_separately_promoted_or_dismissed(self):
        notes=[dict(kind='script',text='Review translation'),dict(kind='voice',text='Check tags')]
        answer=contracts.validated('direct',{**DIRECT,'notes':notes})
        workflow.follow_notes(self.folder,self.beat,answer['notes'])
        self.assertEqual(self.gate(),'released')
        self.assertEqual(api.request('GET','tickets',{**self.args,'open':1},self.root),[])
        listed=api.request('GET','tickets',{**self.args,'notes':1},self.root)
        self.assertEqual([(r['kind'],r['scope'],r['status']) for r in listed],
                         [('script',self.beat,'note'),('voice',self.beat,'note')])
        ticket_events=[e for e in events.since(self.folder) if e['stage']=='ticket']
        self.assertEqual([e['status'] for e in ticket_events],['note','note'])
        out=StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli.main(['tickets',self.folder.name,'--notes','--open'],self.root),0)
        self.assertEqual(json.loads(out.getvalue()),listed)
        proposal=dict(by='gemini',reason='test promotion',ops=[])
        out=StringIO()
        with patch.object(workflow,'proposal',return_value=(proposal,{})),\
                patch.object(router,'background') as background,redirect_stdout(out):
            self.assertEqual(cli.main(['resolve',self.folder.name,listed[0]['id'],'promote',
                                       '--assignee','script'],self.root),0)
            background.assert_not_called()
        promoted=router.tickets(self.folder,True)
        self.assertEqual([(r['id'],r['assignee'],r['status']) for r in promoted],
                         [(listed[0]['id'],'script','preview')])
        self.assertEqual(json.loads(out.getvalue()),promoted[0])
        self.assertEqual(self.gate(),'paused')
        dismissed=api.request('POST','ticket/resolve',{**self.args,'ticket':listed[1]['id'],
                                                      'action':'dismiss'},self.root)['ticket']
        self.assertEqual(dismissed['status'],'rejected')
        self.assertEqual(router.tickets(self.folder,True,notes=True),[])

    def test_story_and_needs_human_are_the_only_blocking_notes(self):
        notes=[dict(kind='asset',text='Rainy image'),dict(kind='story',text='Which ending'),
               dict(kind='direct',text='Approve shot',needsHuman=True)]
        contracts.validated('direct',{**DIRECT,'notes':notes})
        workflow.follow_notes(self.folder,self.scene,notes,'gemini')
        self.assertEqual(self.gate(),'paused')
        self.assertEqual([(r['kind'],r['status'],r['by']) for r in router.tickets(self.folder,True)],
                         [('story','waiting-user','gemini'),('direct','waiting-user','gemini')])
        self.assertEqual([r['kind'] for r in router.tickets(self.folder,True,notes=True)],['asset'])
        old={**DIRECT,'notes':dict(forWriter=['Legacy writer note'],
                                  forVoice=[dict(text='Explicit audio decision',needsHuman=True)],
                                  assetRequests=[])}
        contracts.validated('direct',old)
        workflow.follow_notes(self.folder,self.scene,old['notes'])
        self.assertEqual({r['kind'] for r in router.tickets(self.folder,True,notes=True)},{'asset','script'})
        self.assertEqual({r['kind'] for r in router.tickets(self.folder,True)},{'story','direct','voice'})

    def test_legacy_migration_keeps_id_and_does_not_convert_human_tickets(self):
        old=router.initial(self.folder,'Legacy director note',self.scene,'claude')
        old=router.save(self.folder,old,'waiting-user',assignee='voice',intent='followup',
                        route=dict(via='note',matched=['voice']))
        self.assertEqual(self.gate(),'released')
        human=router.initial(self.folder,'Actual human request',self.beat,'human')
        router.save(self.folder,human,'waiting-user',assignee='voice',intent='followup',
                    route=dict(via='note',matched=['voice']))
        self.assertEqual(router.migrate_notes(self.folder),1)
        self.assertEqual(router.migrate_notes(self.folder),0)
        note=router.tickets(self.folder,True,notes=True)[0]
        self.assertEqual((note['id'],note['scope'],note['kind']),(old['id'],old['scope'],'voice'))
        self.assertEqual([r['id'] for r in router.tickets(self.folder,True)],[human['id']])
        self.assertEqual(self.gate(),'paused')

    def test_invalid_fish_tags_are_rejected_per_voice_op_with_validator_reason(self):
        fields=[('tags','[calm]はい。[happy]そうです。[sad]行きます。'),
                ('tags','はい。[calm]そうです[sad]。行きます。'),
                ('tags','[calm]いいえ。そうです。行きます。'),
                ('speed',.95),('tags','[calm] はい。そうです。[sad] 行きます。')]
        change=dict(by='gemini',reason='Voice direction',ops=[
            dict(op='set',path='scenes/s01/beats/b01/voice/'+field,value=value) for field,value in fields])
        result=board_patch.apply_patch(self.folder,change)
        self.assertEqual(len(result['applied']),2)
        self.assertEqual([r['reason'].split()[1] for r in result['rejected']],
                         ['tag-total','tag-position','text-changed'])
        board=model.read(self.folder/'storyboard.json')
        voice=board['scenes'][0]['beats'][0]['voice']
        self.assertEqual(voice,dict(speed=.95,tags=fields[-1][1]))

    def test_voice_director_drops_only_invalid_tags_from_the_response(self):
        answer=dict(beats=[dict(id='b01',voice=dict(speed=.95,tags='[calm]はい。[happy]そうです。[sad]行きます。'),
                                reason='Voice direction')])
        with patch.object(workflow.prompts,'render',return_value='fixture'),patch.object(contracts,'ask',return_value=answer):
            self.assertTrue(workflow.author(self.folder,'s01',['voicedir']))
        board=model.read(self.folder/'storyboard.json')
        self.assertEqual(board['scenes'][0]['beats'][0]['voice'],dict(speed=.95))
        rejected=[e['msg'] for e in events.since(self.folder) if e['status']=='rejected']
        self.assertEqual(len(rejected),1)
        self.assertIn('tag-total',rejected[0])

    def test_tags_preserve_subtitle_text_before_reading_normalization(self):
        actual=model.tag_errors('283プロです。','[calm] つばさプロです。',strict=True)
        self.assertIn('text-changed',[issue['code'] for issue in actual])
        self.assertEqual(model.tag_errors('283プロです。','[calm] 283プロです。',strict=True),[])
