"""覆盖日常编创、原子补丁、确定性重算及崩溃恢复。"""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch as mock

from core import ROOT
from kbs import api
from kbs.sb import model,patch,markup,compile,importers
from kbs.pipeline import channels,events,runner
from kbs.rules import resolve
from kbs.agents import tts

DEMO = ROOT/'examples/demo-fake/demo.kbs.txt'
TEXT = '# 预约卡\n@模式 manual\n== 事务所\nP: おはよう。 || 早上好。\n真乃: はい。 || 好的。\n'
STAGES = ['script','direct','voice','align','preview']


class Board(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.folder=model.directory('zz-test',self.root)
        api.import_production('zz-test','markup',text=TEXT,root=self.root)
        self.sb=model.read(self.folder/'storyboard.json')
        self.ids=[b['id'] for b in self.sb['scenes'][0]['beats']]
        self.path='scenes/s01/beats/'+self.ids[0]+'/'

    def change(self,by,*ops,preview=False):
        return (patch.preview_patch if preview else patch.apply_patch)(self.folder,dict(by=by,reason='联调',ops=list(ops)))

    def set(self,path,value):
        return dict(op='set',path=self.path+path,value=value)

    def run_fake(self):
        return runner.run(self.folder,engine='fake',stages=STAGES)

    def test_schema_partial_preview_rollback(self):
        before=(self.folder/'storyboard.json').read_bytes()
        ops=[self.set('face/eye','left'), self.set('voice/typo',1)]
        for op in [self.set('voice/tags','[sad] 別人。'), self.set('face/cues',[{'note':'理由'}]*4),
                   self.set('face/cues',[{'eye':'away'}])]:
            self.assertEqual(len(self.change('claude',op)['rejected']),1)
        preview=self.change('human',*ops,preview=True)
        self.assertEqual(len(preview['rejected']),1)
        self.assertIsNone(preview['revision'])
        self.assertEqual(before,(self.folder/'storyboard.json').read_bytes())
        self.assertFalse((self.folder/'history').exists())
        res=self.change('human',*ops)
        self.assertEqual(res['applied'],preview['applied'])
        self.assertEqual(res['rejected'],preview['rejected'])
        self.assertEqual(res['stale'],preview['stale'])
        patch.rollback(self.folder,res['revision'])
        self.assertEqual(self.sb,model.read(self.folder/'storyboard.json'))

    def test_all_lock_scopes(self):
        self.change('human',dict(op='lock',path=self.path+'voice/speed'))
        for op in [self.set('voice/speed',.8), self.set('voice',{'speed':1.2}),
                   dict(op='delete_beat',scene='s01',beat=self.ids[0]),dict(op='delete_scene',scene='s01'),
                   dict(op='unlock',path=self.path+'voice/speed')]:
            self.assertEqual(len(self.change('gemini',op)['rejected']),1)
        r=self.change('human',self.set('voice/speed',1.2),self.set('face/eye','left'))
        self.assertEqual(len(r['applied']),2)
        self.assertTrue(self.change('claude',self.set('face/eye','right'))['rejected'])
        self.change('human',dict(op='unlock',path=self.path+'voice/speed'))
        self.assertFalse(self.change('codex',self.set('voice/speed',1))['rejected'])
        self.change('human',dict(op='lock',path=self.path+'voice'))
        self.assertTrue(self.change('rule',self.set('voice/emotion','sad'))['rejected'])
        self.change('human',dict(op='lock',path=self.path+'*'))
        r=self.change('claude',self.set('timing/post',2),dict(op='set',path='scenes/s01/title',value='下午'))
        self.assertEqual((len(r['applied']),len(r['rejected'])),(1,1))
        self.change('human',dict(op='lock',path='scenes/s01/*'))
        self.assertTrue(self.change('rule',dict(op='insert_beat',scene='s01',value={'speaker':'producer','sub':{'ja':'はい。','zh':'好。'}}))['rejected'])
        self.change('human',dict(op='lock',path='*'))
        self.assertTrue(self.change('codex',dict(op='set',path='title',value='早晨'))['rejected'])

    def test_human_autolock_switch(self):
        self.change('human',dict(op='set',path='autoLockHuman',value=False))
        self.change('human',self.set('voice/speed',1.1))
        self.assertFalse(self.change('gemini',self.set('voice/speed',.9))['rejected'])

    def test_local_changes_cache_insert(self):
        self.run_fake()
        def audio():
            return {i:d['audioFingerprint'] for i,d in model.read(self.folder/'takes/measured.json').items()}
        original=audio()
        start=events.since(self.folder)[-1]['seq']
        self.change('human',self.set('face/expr','angry'))
        self.run_fake()
        self.assertEqual(audio(),original)
        self.assertFalse([e for e in events.since(self.folder,start) if e['stage']=='voice'])
        r=self.change('human',self.set('sub/ja','またね。'))
        self.assertEqual([e['scope']['beat'] for e in r['stale'] if e['stage']=='voice'],self.ids[:1])
        self.run_fake()
        self.assertNotEqual(original[self.ids[0]],audio()[self.ids[0]])
        self.change('human',self.set('sub/ja','おはよう。'))
        self.run_fake()
        self.assertEqual(original,audio())
        self.assertTrue(any('命中录音缓存' in e['msg'] for e in events.since(self.folder)))
        result=self.change('human',dict(op='insert_beat',scene='s01',after=self.ids[0],value=dict(speaker='hiori',sub={'ja':'そうね。','zh':'是啊。'})))
        self.assertRegex(result['applied'][0]['id'],r'^s01-[a-z2-7]{4}$')
        self.run_fake()
        after=audio()
        self.assertEqual({k:after[k] for k in original},original)
        self.assertEqual(len(after),3)

    def test_kill_restart(self):
        script="""
import sys,time
from pathlib import Path
from kbs.agents import tts
from kbs.pipeline import runner
folder=Path(sys.argv[1])
original=tts.take
def delayed(folder,key,line,v,notify):
    if line['speaker']=='mano':
        (folder/'second-started').touch()
        time.sleep(90)
    return original(folder,key,line,v,notify)
tts.take=delayed
runner.run(folder,engine='fake',stages=['script','direct','voice','align','preview'])
"""
        proc=subprocess.Popen([sys.executable,'-B','-c',script,str(self.folder)],cwd=ROOT,
                              stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
        try:
            end=time.monotonic()+35
            while not (self.folder/'second-started').exists() and time.monotonic()<end and proc.poll() is None:
                time.sleep(.05)
            self.assertTrue((self.folder/'second-started').exists())
        finally:
            proc.kill()
            proc.communicate(timeout=10)
        first,second=self.ids
        previous=runner.state_of(self.folder)['beats']
        self.assertEqual(previous[first]['preview']['status'],'done')
        self.assertEqual(previous[second]['voice']['status'],'running')
        self.assertEqual(self.run_fake()['voiced'],2)
        log=events.since(self.folder)
        count=lambda i: sum(e['scope'].get('beat')==i and e['stage']=='voice' and e['status']=='running' for e in log)
        self.assertEqual((count(first),count(second)),(1,2))

    def test_markup_and_demo_lint(self):
        from lint_script import lint
        sb=markup.parse(DEMO.read_text('utf8'))
        self.assertEqual(sb,markup.parse(markup.dump(sb)))
        text='\n'.join('### 分场 '+s['title']+'\n'+'\n'.join(
            '- **'+b['speaker']+'（日语语音）**：'+b['sub']['ja']+'\n  - **【中文对照】**：'+b['sub']['zh'] for b in s['beats']) for s in sb['scenes'])
        issues,_=lint(text)
        self.assertFalse([i for i in issues if i['severity']=='error'],issues)
        path=self.root/'bilingual.md'
        path.write_text(text,encoding='utf8')
        fresh,_=importers.from_bilingual(path)
        self.assertEqual(sum(len(s['beats']) for s in fresh['scenes']),10)
        self.assertEqual(fresh['scenes'][0]['id'],'s01')
        for bad in ['P（快）: はい。 || 好。','@停乐 1']:
            with self.assertRaises(ValueError):
                markup.parse(TEXT+bad)
        template=markup.parse('# 暗室\n== 灯 | 滤镜=停电 | 转场=滑入\n真乃（黑化·看你）: はい。 || 好。 [镜头:推近]\n')
        project,resolved=compile.build(template,{})
        line=project['scenes'][0]['lines'][0]
        self.assertEqual(line['camera'],'zoom_in')
        self.assertEqual(line['emotion'],'angry')
        self.assertIn('warning',resolved['s01'][line['id']]['face.expr'])
        self.assertEqual(project['scenes'][0]['bgFilter'][0]['alpha'],.60)

    def test_exclusive_and_gate(self):
        occupied=threading.Event()
        acquired=threading.Event()
        finish=threading.Event()
        def first():
            with channels.acquire(self.root,'tts-irodori',probe=lambda _: ''):
                occupied.set()
                finish.wait(3)
        def second():
            with channels.acquire(self.root,'render',probe=lambda _: '',interval=.01):
                acquired.set()
        a=threading.Thread(target=first)
        b=threading.Thread(target=second)
        a.start()
        self.assertTrue(occupied.wait(1))
        b.start()
        self.assertFalse(acquired.wait(.1))
        finish.set()
        a.join(2)
        b.join(2)
        self.assertTrue(acquired.is_set())
        ev=lambda stage,status,at: dict(stage=stage,status=status,scope={'scene':'s01'},at=at,msg='t1')
        sample=[ev('mix','done',0),ev('playback','ended',10),ev('ticket','open',20),ev('ticket','closed',50)]
        self.assertEqual(events.release(sample[:1],'s01','after-scene',now=10)['status'],'playable')
        self.assertEqual(events.release(sample[:3],'s01','after-scene',now=40)['remaining'],80)
        self.assertEqual(events.release(sample,'s01','after-scene',now=100)['remaining'],30)
        self.assertEqual(events.release(sample,'s01','after-scene',now=141)['status'],'released')

    def test_failures_still_compile_and_direct_hook(self):
        self.change('human',dict(op='set',path='mode',value='semi'))
        with mock('kbs.pipeline.workflow.proposal',return_value=({'ops':[]},{})), mock.object(tts,'take',side_effect=ValueError('测试自检失败')):
            self.run_fake()
        row=runner.state_of(self.folder)['beats'][self.ids[0]]
        self.assertEqual(row['direct']['status'],'done')
        self.assertEqual(runner.state_of(self.folder)['scenes']['s01']['direct']['status'],'done')
        self.assertEqual(row['voice']['status'],'blocked')
        line=compile.publish(self.folder)['scenes'][0]['lines'][0]
        self.assertNotIn('audio',line)
        self.assertEqual(line['text'],'おはよう。')

    def test_manual_caption_and_provenance(self):
        line=dict(id='b1',speaker='mano',text='はい。',translation='好。',captionCuesManual=True,
                  captionCues=[dict(start=0,end=1,text='好。')],duration=1)
        b,data=importers.split_line(line)
        self.assertIn('pages',b['sub'])
        self.assertNotIn('captionCues',data)
        self.assertEqual(compile.beat_line(self.sb,self.sb['scenes'][0],b,data)[0],line)
        self.change('human',self.set('timing/post',1.4))
        field=model.read(self.folder/'resolved.json')['s01'][self.ids[0]]['timing.post']
        self.assertEqual((field['source'],field['locked'],field['value']),('human',True,1.4))
