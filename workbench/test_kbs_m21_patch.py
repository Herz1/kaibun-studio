import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch as mock

from kbs import assets
from kbs.pipeline import runner
from kbs.sb import model, patch


class PatchValidation(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.folder=model.directory('m21-patch',self.root)
        board=model.new(self.folder.name)
        board['scenes']=[dict(id='s01',title='Room',beats=[
            dict(id='b01',speaker='mano',sub={'ja':'はい。','zh':'是。'}),
            dict(id='b02',speaker='mano',sub={'ja':'そう。','zh':'对。'}),
        ]),dict(id='s02',title='Hall',beats=[])]
        runner.initialize(self.folder,board,{})
        model.write(self.root/'library/sounds.json',[
            dict(id='test-se',kind='se',url='/media/library/door.wav'),
        ])
        model.write(self.root/'library/backgrounds.json',[
            dict(id='test-bg',kind='background',url='/media/library/room.jpg'),
        ])

    def set(self, path, value):
        return dict(op='set',path='scenes/s01/beats/b01/'+path,value=value)

    def apply(self, *ops, preview=False, by='claude'):
        invoke=patch.preview_patch if preview else patch.apply_patch
        return invoke(self.folder,dict(by=by,reason='M2.1 patch',ops=list(ops)))

    def beat(self):
        return model.read(self.folder/'storyboard.json')['scenes'][0]['beats'][0]

    def test_two_good_ops_survive_one_bad_enum(self):
        result=self.apply(self.set('face/expr','gentle'),self.set('face/eye','invalid'),
                          self.set('timing/post',1.3))
        self.assertEqual((len(result['applied']),len(result['rejected'])),(2,1))
        self.assertIn('枚举',result['rejected'][0]['reason'])
        self.assertEqual(self.beat()['face'],{'expr':'gentle'})
        self.assertEqual(self.beat()['timing']['post'],1.3)

    def test_drop_unknown_key_keep_music_drop_disconnect_guard(self):
        op=dict(op='set',path='scenes/s01/music/drops',
                value=[dict(lineId='b02',offset=0,duration=2,fadeOut=.2,reason_note='discard',fadeIn=.1)])
        preview=self.apply(op,preview=True)
        self.assertEqual({w['path'] for w in preview['warnings']},
                         {op['path']+'/0/reason_note',op['path']+'/0/fadeIn'})
        self.assertIsNone(preview['revision'])
        result=self.apply(op)
        self.assertEqual(result['warnings'],preview['warnings'])
        self.assertEqual(result['applied'][0]['value'],[dict(lineId='b02',offset=0,duration=2,fadeOut=.2)])
        move=dict(op='move_beat',scene='s01',beat='b02',toScene='s02')
        rejected=self.apply(move)['rejected']
        self.assertIn('b02',rejected[0]['reason'])
        self.assertIsNotNone(model.select(model.read(self.folder/'storyboard.json')['scenes'][0]['beats'],'b02'))

    def test_sfx_timing_catalogue_and_asset_requests(self):
        start=dict(id='test-se',at='start')
        result=self.apply(self.set('sfx',[start]),self.set('sfx',[dict(start,at='soon')]))
        self.assertEqual((len(result['applied']),len(result['rejected'])),(1,1))
        self.assertIn('soon',result['rejected'][0]['reason'])
        self.assertEqual(self.beat()['sfx'],[start])
        for time in ('end','page:2',.35):
            self.assertFalse(self.apply(self.set('sfx/0/at',time))['rejected'])
        missing=self.set('sfx/0/id','absent-se')
        self.assertEqual(self.apply(missing,preview=True)['notes']['assetRequests'][0]['want'],'absent-se')
        self.assertFalse((self.root/'library/requests.jsonl').exists())
        result=self.apply(missing,dict(op='set',path='scenes/s01/set/background',value='absent-bg'))
        self.assertEqual(len(result['rejected']),2)
        self.assertEqual(assets.requests(self.root),[])
        result=self.apply(missing,dict(op='set',path='scenes/s01/set/background',value='absent-bg'),
                          self.set('timing/post',1.1))
        self.assertEqual(len(result['applied']),1)
        self.assertEqual({r['want'] for r in assets.requests(self.root)},{'absent-se','absent-bg'})
        self.assertFalse(self.apply(dict(op='set',path='scenes/s01/set/background',value='test-bg'))['rejected'])

    def test_face_animation_belongs_to_outfit_and_locked_asset_wins(self):
        with mock('kbs.sb.semantics.face_animations',return_value={'face_surp'}):
            result=self.apply(self.set('face/expr','face_surp'),self.set('face/animation','face_surp'),
                              self.set('face/animation','face_unavailable'))
        self.assertEqual((len(result['applied']),len(result['rejected'])),(1,2))
        self.assertEqual(result['notes']['assetRequests'][0]['kind'],'animation')
        self.apply(dict(op='lock',path='scenes/s01/set/background'),by='human')
        missing=self.apply(dict(op='set',path='scenes/s01/set/background',value='absent-bg'))
        self.assertIn('被锁定',missing['rejected'][0]['reason'])
        self.assertEqual(missing['notes']['assetRequests'],[])

    def test_invalid_scope_and_failed_compile_leave_good_edits(self):
        bad_cue=self.set('face/cues',[dict(at='soon',note='invalid time')])
        missing=dict(op='set',path='scenes/s01/beats/absent/timing/post',value=1)
        malformed=dict(op='delete_beat',path='scenes/s01/not-beats/b02')
        result=self.apply(bad_cue,missing,malformed,self.set('timing/post',1.2))
        self.assertEqual((len(result['applied']),len(result['rejected'])),(1,3))
        self.assertNotIn('face',self.beat())
