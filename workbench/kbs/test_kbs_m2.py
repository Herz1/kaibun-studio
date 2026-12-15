"""M2 离线验收。替身仅占用外部作业、录音与视频编码的边界。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, redirect_stdout, redirect_stderr
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import core
import audio_tools
import bgm_plan
import music
from PIL import Image
from kbs import api, assets, cli, router
from kbs.agents import claude_director as claude, contracts, gemini_agy as agy, gemini_api, render, tts
from kbs.agents.providers import runtime as providers
from kbs.pipeline import channels, control, events, runner, workflow
from kbs.sb import model, patch as storyboard

DIRECT = dict(summary='留给角色反应', ops=[], notes=dict(forWriter=[], forVoice=[], assetRequests=[]))
SCRIPT = dict(notes='', beats=[dict(speaker='mano', ja='おはようございます。', zh='早上好。', monologue=False, intent='问候'),
                               dict(speaker='mano', ja='ありがとうございます。', zh='谢谢。', monologue=True, intent='安心')])
OUTLINE = dict(title='预约卡', logline='失物', doubleCore='预约', trigger='一张卡', layers=['误会','传话','解开'],
               hook='明天见', curve=[dict(scene=1,tension=20,why='铺垫')], notes='',
               scenes=[dict(title=f'第{i}场', time='午后', place='事务所', backgroundHint=f'房间{i}',
                            cast=['mano'], purpose='澄清误会', keyMoments=[], mood='daily', beatsTarget=2)
                       for i in range(1,4)])


class Runtime(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.folder = model.directory('m2-story', self.root)
        self.host = self.root/'agents-host'
        self.host.mkdir()
        for filename in ('agy-run.mjs','jobs.mjs'):
            (self.host/filename).touch()
        self.exe = self.host/'claude.exe'
        self.exe.touch()
        self.stack.enter_context(patch.dict(os.environ, KAIBUN_AGY_HOME=str(self.host), KAIBUN_CLAUDE_CLI=str(self.exe)))
        self.calls = []
        self.acks = []
        self.frames = []
        self.outputs = {}
        self.scripts = []
        self.direct = DIRECT
        self.voice = lambda prompt: dict(beats=[])
        self.stub(agy, 'command', self.agy_command)
        real_run = subprocess.run

        def process(args, **kwargs):
            if str(args[0]) == str(self.exe):
                self.assertEqual(args[args.index('--model')+1], 'opus')
                self.assertEqual(json.loads(args[args.index('--json-schema')+1]), contracts.schema('direct'))
                self.assertEqual(args[-4:], ['--tools','','--max-turns','1'])
                prompt = kwargs.get('input') or args[2]
                self.calls.append(('direct', prompt))
                value = self.direct(prompt) if callable(self.direct) else self.direct
                return subprocess.CompletedProcess(args,0,json.dumps({'structured_output':value,'total_cost_usd':.012}))
            return real_run(args, **kwargs)
        self.stub(subprocess, 'run', process)
        self.stub(render, 'invoke', self.encode)
        # 使用临时音轨，字幕对齐、分场混音和交付检查均走实际模块。
        take = tts.take
        self.stub(tts, 'take', lambda folder,key,line,v,notify: take(folder,key,line,{**v,'engine':'fake'},notify))
        self.stack.enter_context(patch.dict(core.MOUNTS, audio=self.root/'work/audio'))
        for key in ('WORK','OUTPUTS','PROJECTS'):
            self.stub(core,key,self.root/key.lower())
        for module in (audio_tools,music):
            self.stub(module,'WORK',core.WORK)
        self.stub(bgm_plan,'LIBRARY',self.root/'library')
        asset_path=core.asset_path
        def local_asset(url):
            if url in {f'/media/library/bg{i}.jpg' for i in range(1,4)}:
                return self.root/url.removeprefix('/media/')
            return asset_path(url)
        self.stub(core,'asset_path',local_asset)
        self.stub(render.core,'catalog',lambda: {'outfits':core.outfits()})
        acquire = channels.acquire
        self.stub(channels,'acquire',lambda root,name,notify=lambda m:None: acquire(root,name,notify,probe=lambda _: ''))
        self.stub(router,'background',self.schedule)
        self.tasks = []
        backgrounds = []
        for i in range(1,4):
            name = f'bg{i}.jpg'
            file = self.root/'library'/name
            file.parent.mkdir(exist_ok=True)
            Image.new('RGB',(8,8),(i,0,0)).save(file)
            backgrounds.append(dict(id=f'bg{i}',name=f'房间{i}',url='/media/library/'+name,tags=[]))
        model.write(self.root/'library/backgrounds.json', backgrounds)

    def stub(self,obj,name,value):
        return self.stack.enter_context(patch.object(obj,name,value))

    def schedule(self,fn,*args):
        self.tasks.append((fn,args))

    def drain(self):
        while self.tasks:
            fn,args = self.tasks.pop(0)
            fn(*args)

    def encode(self,argv):
        if argv[0]=='node':
            self.assertEqual(Path(argv[1]).name,'render_video.mjs')
            for arg,value in [('--codec','nvenc'),('--preset','p5'),('--crf','20'),('--width','1920'),('--fps','30')]:
                self.assertEqual(argv[argv.index(arg)+1],value)
            self.frames.append(int(argv[argv.index('--start-frame')+1]))
            Path(argv[argv.index('--output')+1]).write_bytes(b'test video chunk')
        else:
            self.assertIn('concat',argv)
            Path(argv[-1]).write_bytes(b'test concatenation')

    def agy_command(self,script,*args):
        if script=='jobs.mjs':
            if args[0]=='ack':
                self.acks.append(args[1:])
            return ''
        tier,path = args[:2]
        stage = path.name.split('-')[0]
        prompt = path.read_text('utf-8')
        batch = stage=='voice' and '用户对本场的语音意见：[]' in prompt
        self.assertEqual(tier,'create' if batch else 'write')
        self.calls.append((stage,prompt))
        job = 'job-'+str(len(self.calls))
        if stage in self.outputs and self.outputs[stage]:
            raw = self.outputs[stage].pop(0)
        else:
            value = {'script':self.scripts.pop(0) if stage=='script' and self.scripts else SCRIPT,
                     'voice':self.voice(prompt) if stage=='voice' else {},'outline':OUTLINE,'direct':DIRECT}[stage]
            raw = '说明\n```json\n'+json.dumps(value,ensure_ascii=False)+'\n```\n```json\n{}\n```'
        last = self.host/'data/runs'/job/'last.md'
        last.parent.mkdir(parents=True)
        if raw is not None:
            last.write_text(raw,encoding='utf-8')
        return 'launched agy job '+job

    def board(self,mode='semi',window=0):
        text = '# 工单验收\n@模式 '+mode+'\n== 午后\n真乃: はい。 || 好。\n真乃: おはよう。 || 早上好。\n'
        api.import_production(self.folder.name,'markup',text=text,root=self.root)
        self.change('silenceWindow',window)
        return [b['id'] for b in self.scene()['beats']]

    def change(self,path,value,by='human',op='set'):
        return storyboard.apply_patch(self.folder,dict(by=by,reason='验收',ops=[dict(op=op,path=path,value=value)]))

    def scene(self):
        return model.read(self.folder/'storyboard.json')['scenes'][0]

    def test_three_scenes_cli_stream_cache_and_asset_stamp(self):
        out,err = StringIO(),StringIO()
        with redirect_stdout(out),redirect_stderr(err):
            code = cli.main(['new',self.folder.name,'--idea','一张预约卡','--cast','mano','--length','short','--mode','auto'],self.root)
        log = events.since(self.folder)
        self.assertEqual(code,0,(err.getvalue(),[e for e in log if e['status'] in ('blocked','failed')]))
        state = json.loads(out.getvalue())
        self.assertEqual((state['preview'],state['voiced']), (6,6))
        self.assertEqual({g['status'] for g in state['release'].values()},{'released'})
        seq = lambda sid,stage,status: next(e['seq'] for e in log if e['scope'].get('scene')==sid and e['stage']==stage and e['status']==status)
        self.assertLess(seq('s01','gate','playable'),seq('s03','script','done'))
        self.assertTrue((self.root/'outputs/m2-story.mp4').is_file())
        report = (self.folder/'delivery.md').read_text('utf-8')
        for name in ['句内拍/秒','句间留白','身体动作/分','换页同步','字幕页/分','审片检查']:
            self.assertIn(name,report)
        self.assertEqual(len(self.frames),3)
        count = len(self.calls)
        runner.run(self.folder)
        self.assertEqual(len(self.calls),count)
        self.assertEqual(len(self.frames),3)
        stamp = self.root/'library/bg2.jpg'
        t = stamp.stat().st_mtime_ns+10**9
        os.utime(stamp,ns=(t,t))
        render.export(self.folder)
        self.assertEqual(self.frames[3:],self.frames[1:2])
        self.assertTrue(all(a[1:] == ('pass','kbs runtime') for a in self.acks))
        print('三场验收：首场可播事件',seq('s01','gate','playable'),'第三场台本完成事件',seq('s03','script','done'),
              '；首次角色调用',count,'；重跑 0；背景变更重渲帧起点',self.frames[-1])
        print(report)

    def test_lint_retry_and_blocked_ticket(self):
        workflow.create(self.root,dict(id=self.folder.name,idea='失物',cast=['mano']))
        workflow.outline(self.folder)
        bad = {**SCRIPT,'beats':[{**SCRIPT['beats'][0],'ja':'はい...。'}]}
        self.scripts=[bad,SCRIPT,bad,bad,bad]
        self.assertTrue(workflow.author(self.folder,'s01',['script']))
        self.assertIn('省略号', [p for s,p in self.calls if s=='script'][1])
        self.assertFalse(workflow.author(self.folder,'s02',['script']))
        self.assertEqual(runner.state_of(self.folder)['scenes']['s02']['script']['status'],'blocked')
        self.assertEqual(router.tickets(self.folder,True)[0]['assignee'],'user')
        self.assertFalse(model.read(self.folder/'storyboard.json')['scenes'][1]['beats'])

    def test_agy_retry_first_fence_ack_and_failure(self):
        workflow.create(self.root,dict(id=self.folder.name,idea='短片'))
        self.outputs['outline']=['```json\nbad\n```']
        workflow.outline(self.folder)
        self.assertEqual([a[1] for a in self.acks],['fail','pass'])
        self.assertIn('上次输出未通过校验',self.calls[-1][1])
        self.outputs['script']=['```json\n{}\n```',None]
        self.assertFalse(workflow.author(self.folder,'s01',['script']))
        self.assertEqual([a[1] for a in self.acks[-2:]],['fail','fail'])
        self.assertTrue(any(e['stage']=='script' and e['status']=='failed' and '没有输出' in e['msg'] for e in events.since(self.folder)))

    def test_direct_permissions_and_voice_validation(self):
        a,b=self.board()
        prefix=f'scenes/s01/beats/{a}/'
        self.change(prefix+'face/eye','away')
        self.direct={**DIRECT,'ops':[dict(op='set',path=prefix+field,value=value,reason='看向说话人')
                                    for field,value in [('sub/ja','別の文。'),('face/eye','camera'),('timing/post',1.3)]]}
        self.voice=lambda p:dict(beats=[dict(id=a,voice=dict(tags='別の文。'),reason='错误'),dict(id=b,voice=dict(speed=.96),reason='呼吸')])
        self.assertTrue(workflow.author(self.folder,'s01',['voicedir','direct']))
        one,two=self.scene()['beats']
        self.assertEqual((one['sub']['ja'],one['face']['eye'],two['voice']['speed']),('はい。','away',.96))
        self.assertEqual(one['_why']['timing.post'],'看向说话人')
        self.assertEqual(model.read(self.folder/'resolved.json')['s01'][a]['timing.post']['reason'],'看向说话人')
        self.assertEqual(len([e for e in events.since(self.folder) if e['status']=='rejected']),3)

    def test_claude_api_queue_budget_answer_delegate(self):
        self.board()
        scope={'scene':'s01'}
        with patch.dict(os.environ,KAIBUN_CLAUDE_CLI='missing',ANTHROPIC_API_KEY='unit-test'), patch.object(gemini_api,'post',return_value={'content':[{'type':'tool_use','input':DIRECT}]}) as send:
            self.assertEqual(claude.call(self.folder,'任务','api',scope),DIRECT)
            self.assertEqual(send.call_args.args[1]['model'],'claude-opus-5-5')
        self.change('budget/claudeCalls',1)
        self.assertEqual(claude.remaining(self.folder),0)
        self.assertFalse(workflow.author(self.folder,'s01',['direct']))
        task=claude.queue(self.folder)[0]
        self.assertEqual(task['scope'],scope)
        answer=self.root/'answer.json'
        model.write(answer,DIRECT)
        # 交回后同一提示词可继续全链；这里显式挂起导出以便核验工单。
        with patch.object(workflow,'finish',side_effect=runner.summary),redirect_stdout(StringIO()):
            self.assertEqual(cli.main(['claude-answer',self.folder.name,task['id'],str(answer)],self.root),0)
        self.assertEqual(runner.state_of(self.folder)['scenes']['s01']['direct']['status'],'done')
        with self.assertRaises(contracts.Waiting):
            claude.call(self.folder,'另一个任务','delegate',scope)
        claude.answer(self.folder,'delegate',{'delegate':'gemini'})
        self.assertEqual(claude.call(self.folder,'另一个任务','delegate',scope),DIRECT)
        self.assertTrue(any('第 4 级' in e['msg'] for e in events.since(self.folder)))
        # 单独验证 CLI 返回 result 字符串和缺少凭据的队列。
        with patch.object(subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps({'result':json.dumps(DIRECT)}))):
            self.assertEqual(claude.cli(self.exe,'任务',self.host)[0],DIRECT)
        self.change('budget/claudeCalls',5)
        with patch.dict(os.environ,{'KAIBUN_CLAUDE_CLI':'missing'},clear=True), self.assertRaises(contracts.Waiting):
            claude.call(self.folder,'任务','no-cli',scope)

    def test_direct_gemini_entry(self):
        self.board()
        data={'candidates':[{'content':{'parts':[{'text':json.dumps(SCRIPT)}]}}]}
        with patch.dict(os.environ,{},clear=True), self.assertRaises(ValueError):
            providers.complete_provider(self.folder,'gemini-api','script','文本',{},'no-key')
        with patch.dict(os.environ,GEMINI_API_KEY='unit-test'), patch.object(gemini_api,'post',return_value=data):
            self.assertEqual(providers.complete_provider(self.folder,'gemini-api','script','文本',{},'api'),SCRIPT)

    def test_direction_fields_survive_compilation(self):
        first,second=self.board('manual')
        model.write(self.root/'library/sounds.json',[dict(id='music1',name='试音曲',url='/media/library/music.wav')])
        scope=dict(scene='s01',beat=first)
        result=router.submit(self.folder,'[对:producer][面:ふゆ][低语:是][BGM:试音曲]',scope)
        self.assertEqual(result['status'],'applied',result)
        scene=model.read(self.root/'projects/m2-story.json')['scenes'][0]
        line=scene['lines'][0]
        self.assertEqual((line['addressee'],line['persona'],line['personaLabel']),('producer','front','ふゆ'))
        self.assertTrue(line['voiceStyleManual'])
        self.assertEqual(scene['musicCues'][0]['lineId'],first)
        self.assertNotIn('persona',scene['lines'][1])
        self.assertFalse(self.calls)


    def test_manual_approve_export_and_encoder_failure(self):
        identity=self.folder.name
        first,_=self.board('manual','after-scene')
        args={'id':identity}
        state=runner.run(self.folder,engine='fake')
        self.assertEqual(state['release']['s01']['status'],'playable')
        scope=dict(scene='s01',beat=first)
        ticket=api.request('POST','ticket',{**args,'text':'再想想','scope':scope},self.root)['ticket']
        self.assertEqual(ticket['status'],'waiting-user')
        self.assertEqual(len(api.request('GET','tickets',{**args,'open':'1'},self.root)),1)
        with self.assertRaises(ValueError):
            api.request('POST','approve',{**args,'scene':'s01'},self.root)
        api.request('POST','ticket/resolve',{**args,'ticket':ticket['id'],'action':'reject'},self.root)
        gate=api.request('POST','approve',{**args,'scene':'s01'},self.root)
        self.assertEqual(gate['status'],'released')
        self.assertFalse((self.folder/'export.json').exists())
        with patch.object(render,'invoke',side_effect=RuntimeError('Chromium 启动失败')) as encode:
            with self.assertRaisesRegex(RuntimeError,'Chromium'):
                api.request('POST','export',args,self.root)
            self.assertEqual(encode.call_count,1)
        self.assertFalse((self.root/'outputs'/f'{identity}.mp4').exists())
        self.assertEqual(events.since(self.folder)[-1]['status'],'failed')
        result=api.request('POST','export',args,self.root)
        self.assertTrue(Path(result['file']).is_file())
        self.assertFalse(self.calls)

    def test_protected_id_manual_and_force_cache(self):
        old=self.root/'projects/old.json'
        model.write(old,dict(id='old',legacy=True))
        before=old.read_bytes()
        with self.assertRaises(ValueError):
            workflow.create(self.root,dict(id='old',idea='测试'))
        with self.assertRaises(ValueError):
            api.import_production('old','markup',text='# 测试',root=self.root)
        self.assertEqual(old.read_bytes(),before)
        a,b=self.board('manual')
        stages=['voice','align','preview']
        runner.run(self.folder,stages=stages,engine='fake')
        audio=lambda:{k:v['audioFingerprint'] for k,v in model.read(self.folder/'takes/measured.json').items()}
        first=audio()
        runner.run(self.folder,{'beats':[a]},stages,engine='fake',force=True)
        second=audio()
        self.assertNotEqual(first[a],second[a])
        self.assertEqual(first[b],second[b])
        self.assertTrue(all((self.folder/'takes'/k/'audio.wav').is_file() for k in [first[a],second[a]]))
        self.change(f'scenes/s01/beats/{a}/voice/seed',None)
        runner.run(self.folder,stages=stages,engine='fake')
        self.assertEqual(first,audio())
        self.assertTrue(any('命中录音缓存' in e['msg'] for e in events.since(self.folder)))
        self.assertFalse(self.calls)

    def test_cancel_queued_running_restart(self):
        a,b=self.board('manual')
        entered,release=threading.Event(),threading.Event()
        take=tts.take
        def delayed(*args):
            entered.set()
            if not release.wait(10):
                raise AssertionError('等待取消超时')
            return take(*args)
        with patch.object(tts,'take',side_effect=delayed),ThreadPoolExecutor(max_workers=2) as workers:
            running=workers.submit(runner.run,self.folder,None,['voice'],'fake','first')
            try:
                self.assertTrue(entered.wait(5))
                rid=control.register(self.folder,run_id='second')
                queued=workers.submit(runner.run,self.folder,None,['voice'],'fake',rid)
                api.request('POST','cancel',{'id':self.folder.name,'runId':rid},self.root)
                self.assertTrue(queued.result(2)['cancelled'])
                control.cancel(self.folder,'first')
            finally:
                release.set()
            self.assertTrue(running.result(5)['cancelled'])
        self.assertEqual(set(model.read(self.folder/'takes/measured.json')),{a})
        before=events.since(self.folder)
        # 一个新进程执行服务模块导入与状态查询，仅显式 run 才启动工作。
        code="import sys,server;from pathlib import Path;from kbs import api;print(api.request('GET','production',{'id':'m2-story'},Path(sys.argv[1]))['state']['voiced'])"
        p=subprocess.run([os.sys.executable,'-B','-c',code,str(self.root)],cwd=core.ROOT,capture_output=True,timeout=30)
        self.assertEqual(p.stdout.strip(),b'1',p.stderr)
        self.assertEqual(before,events.since(self.folder))
        runner.run(self.folder,stages=['voice'],engine='fake')
        self.assertEqual(runner.summary(self.folder)['voiced'],2)

    def test_ticket_fast_routing_and_silence(self):
        a,b=self.board()
        scope=dict(scene='s01',beat=a)
        other=self.scene()['beats'][1]
        for message in ('[特效:白闪]','[停乐:2]','慢一点','加冲击'):
            row=router.submit(self.folder,message,scope)
            self.assertEqual(row['status'],'applied',row)
        self.assertFalse(self.calls)
        self.assertEqual(self.scene()['beats'][1],other)
        self.assertEqual(self.scene()['beats'][0]['voice']['speed'],.95)
        self.assertEqual(self.scene()['beats'][0]['sfx'][0]['stop'],2)
        self.assertEqual(self.scene()['beats'][0]['act']['fx'],['whiteout','crimson_shock'])
        self.drain()
        for msg,role in [('病娇','voice'),('口癖','script'),('镜头','direct'),('音乐','music')]:
            self.assertEqual(router.classify(msg)[2],[role])
        ambiguous=router.submit(self.folder,'台词和语气',dict(scene='s01',beat=b))
        self.assertEqual((ambiguous['status'],set(ambiguous['candidates'])),('waiting-user',{'script','voice'}))
        self.voice=lambda p:dict(beats=[dict(id=b,voice=dict(speed=1.05),reason='用户意见')])
        router.resolve(self.folder,ambiguous['id'],'route','voice')
        fn,args=self.tasks.pop(0)
        preview=fn(*args)
        self.assertEqual(preview['status'],'preview')
        prompt=self.calls[-1][1]
        self.assertIn(b,prompt)
        self.assertNotIn(a,prompt)
        self.assertIn('台词和语气',prompt)
        # 模拟服务中断后预览仍在磁盘，末尾有一条未写完的 UTF-8 记录。
        self.tasks.clear()
        with (self.folder/'tickets.jsonl').open('ab') as stream:
            stream.write(b'{"text":"\xe7')
        router.resume_previews(self.folder)
        start=events.since(self.folder)[-1]['seq']
        self.drain()
        self.assertEqual(router.tickets(self.folder)[-1]['status'],'applied')
        rec=[e['scope']['beat'] for e in events.since(self.folder,start) if e['stage']=='voice' and e['status']=='running']
        self.assertEqual(rec,[b])
        self.change('mode','auto')
        self.voice=lambda p:dict(beats=[dict(id=b,voice=dict(speed=1.03),reason='再慢些')])
        row=router.submit(self.folder,'语速',dict(scene='s01',beat=b))
        fn,args=self.tasks.pop(0)
        self.assertEqual(fn(*args)['status'],'applied')
        self.drain()

    def test_rewrite_redirections_only_receive_the_edited_beat(self):
        first,second=self.board('auto')
        runner.run(self.folder,stages=['voice','align','preview','mix'],engine='fake')
        before=model.read(self.folder/'takes/measured.json')[second]['audioFingerprint']
        self.scripts=[{**SCRIPT,'beats':[SCRIPT['beats'][0]]}]
        ticket=router.submit(self.folder,'改词',{'scene':'s01','beat':first})
        self.drain()
        self.assertEqual(model.select(router.tickets(self.folder),ticket['id'])['status'],'applied')
        self.assertEqual([stage for stage,_ in self.calls],['script','voice','direct'])
        for stage,prompt in self.calls:
            self.assertIn(first,prompt,stage)
            self.assertNotIn(second,prompt,stage)
        self.assertEqual(model.read(self.folder/'takes/measured.json')[second]['audioFingerprint'],before)
