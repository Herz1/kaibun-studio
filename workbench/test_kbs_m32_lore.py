"""Exercise the lore checker at the writer and human patch entry points."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch as mock

from kbs import router
from kbs.agents import contracts
from kbs.lore import guard,storyboard
from kbs.pipeline import events,runner,workflow
from kbs.sb import model,patch


def line(speaker,ja,**lore):
    value=dict(speaker=speaker,ja=ja,zh='你好。',monologue=False,intent='对话')
    return {**value,'lore':lore} if lore else value


class LoreIntegration(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.folder=model.directory('m32-lore',self.root)
        self.sb=model.new(self.folder.name)
        self.sb['scenes']=[dict(id='s01',title='Scene',beats=[])]
        runner.initialize(self.folder,self.sb,{})

    def author(self,rows,**extra):
        answer=contracts.validated('script',dict(beats=rows,notes='',**extra))
        with mock.object(contracts,'ask',return_value=answer),mock.object(workflow.prompts,'render',return_value='offline'):
            return workflow.author(self.folder,'s01',['script'],force=True)

    def test_wrong_call_name_rejects_only_its_writer_operation(self):
        self.assertTrue(self.author([line('mano','灯織さん、行こう。'),line('mano','灯織ちゃん、行こう。')]))
        sb=model.read(self.folder/'storyboard.json')
        self.assertEqual([b['sub']['ja'] for b in sb['scenes'][0]['beats']],['灯織ちゃん、行こう。'])
        rejected=[e['msg'] for e in events.since(self.folder) if e['stage']=='script' and e['status']=='rejected']
        self.assertEqual(len(rejected),1)
        self.assertIn('ADDRESS_UNATTESTED',rejected[0])
        self.assertIn('灯織ちゃん',rejected[0])

    def test_no_accepted_lines_leaves_the_empty_scene_blocked(self):
        self.assertFalse(self.author([line('mano','灯織さん、行こう。')]))
        self.assertEqual(runner.state_of(self.folder)['scenes']['s01']['script']['status'],'blocked')
        self.assertEqual(model.read(self.folder/'storyboard.json')['scenes'][0]['beats'],[])

    def test_human_edit_writes_warning_without_rejecting(self):
        self.assertTrue(self.author([line('mano','灯織ちゃん、行こう。',target='hiori',address_term='灯織ちゃん')]))
        board=model.read(self.folder/'storyboard.json')
        bid=board['scenes'][0]['beats'][0]['id']
        proposal=dict(by='human',reason='user rewrite',ops=[
            dict(op='set',path=f'scenes/s01/beats/{bid}/sub/ja',value='灯織、行こう。')])
        preview=patch.preview_patch(self.folder,proposal)
        self.assertFalse(preview['rejected'])
        self.assertIn('ADDRESS_UNATTESTED',preview['warnings'][0]['reason'])
        self.assertEqual(router.tickets(self.folder,notes=True),[])
        result=patch.apply_patch(self.folder,proposal)
        self.assertFalse(result['rejected'])
        saved=model.read(self.folder/'storyboard.json')['scenes'][0]['beats'][0]
        self.assertEqual(saved['sub']['ja'],'灯織、行こう。')
        note,=router.tickets(self.folder,notes=True)
        self.assertEqual((note['kind'],note['status'],note['needsHuman']),('script','note',False))
        self.assertEqual(note['scope'],{'scene':'s01','beat':bid})

    def test_early_phase_blocks_future_membership_but_other_lines_apply(self):
        rows=[line('luca','私はここで働く。',agency='283',joined_283=True),
              line('mano','明日は練習です。')]
        self.assertTrue(self.author(rows,lore=dict(phase='luca_rival')))
        sb=model.read(self.folder/'storyboard.json')
        self.assertEqual(sb['scenes'][0]['lore']['phase'],'luca_rival')
        self.assertEqual([b['speaker'] for b in sb['scenes'][0]['beats']],['mano'])
        self.assertTrue(any('LUCA_283_TOO_EARLY' in e['msg'] for e in events.since(self.folder)))

    def test_knowledge_violation_and_unknown_fact_are_nonblocking_notes(self):
        lore=dict(phase='cometik',writer_spoiler_tier=2,
                  knowledge=[dict(character_id='mano',does_not_know=['canon_019'])])
        rows=[line('mano','これは秘密です。',assertions=[
            dict(subject='luca',predicate='daughter_of',object='nami',knower='mano'),
            dict(subject='mano',predicate='went_to_school_with',object='luca')])]
        self.assertTrue(self.author(rows,lore=lore))
        notes=router.tickets(self.folder,notes=True)
        self.assertEqual({t['text'].split()[0] for t in notes},
                         {'CHARACTER_KNOWLEDGE_NOT_ESTABLISHED','CLAIM_UNVERIFIED'})
        self.assertTrue(all(t['kind']=='script' and t['status']=='note' for t in notes))

    def test_missing_private_matrix_preserves_public_checks(self):
        guard.database.cache_clear()
        self.addCleanup(guard.database.cache_clear)
        with mock.dict('os.environ', KAIBUN_CALLNAME_MATRIX=str(self.root/'missing-private.json')):
            db=guard.database()
            self.assertEqual((db['source_scope'],db['documented_pairs']),('curated_public',141))
            wrong={'speaker':'mano','sub':{'ja':'灯織さん！'}}
            self.assertEqual([level for level,_ in storyboard.issues(self.sb['scenes'][0],{},wrong)],['error'])
            unknown={'speaker':'president','sub':{'ja':'黛。'},'lore':{'target':'fuyuko','address_term':'黛'}}
            messages=list(storyboard.issues(self.sb['scenes'][0],{},unknown))
            self.assertEqual([level for level,_ in messages],['warning'])
            self.assertIn('CALLNAME_NOT_DOCUMENTED',messages[0][1])
            self.assertEqual(unknown['lore']['address_term'],'黛')
