from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, nullcontext, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

import numpy as np
import audio_tools
import fish_audio
import fish_segments as fs
import fish_v10
import speech_engine as host
from kbs import api, cli, router
from kbs.agents import render, tts
from kbs.pipeline import control, events, runner
from kbs.rules.resolve import voice
from kbs.sb import model


def qa(similarity=1, *, reasons=(), vocals=()):
    return dict(passed=not (reasons or vocals), similarity=similarity, peak=.6,
                transcriptGate=dict(passed=not reasons,reasons=list(reasons)),
                unexpectedVocalizations=list(vocals))


class VoiceReview(unittest.TestCase):
    def setUp(self):
        self.stack=ExitStack()
        self.addCleanup(self.stack.close)
        self.root=Path(self.stack.enter_context(TemporaryDirectory()))
        self.audio=self.root/'work/audio'
        self.audio.mkdir(parents=True)
        (self.audio/'seg').mkdir()
        self.line=dict(id='b01',speaker='mano',text='ほわっ……あ、灯織ちゃん……？')
        self.voice=voice({},dict(speaker='mano',sub={'ja':self.line['text']},
                                voice={'tags':'[startled] ほわっ[break]あ、ひおりちゃん？','engine':'fish'}))
        tts.fake(self.audio/'seg/sample.wav',self.line,self.voice)
        tts.fake(self.audio/'sample.wav',self.line,self.voice)
        self.mock(fs,'AUDIO',self.audio)
        self.mock(fs,'SEG',self.audio/'seg')
        self.mock(tts,'ROOT',self.root)
        self.mock(fish_audio,'request_audio',side_effect=AssertionError('network disabled'))
        self.mock(fish_audio,'ensure_free_offer')
        self.mock(host,'metadata',return_value={})
        self.mock(tts,'acquire',side_effect=lambda *a: nullcontext())

    def mock(self,obj,key,*args,**kw):
        return self.stack.enter_context(patch.object(obj,key,*args,**kw))

    def segment_take(self,s,who,speed,n,**kw):
        return dict(take=n,file='sample.wav',request=s['text'])

    def test_best_passing_segment_and_joined_context(self):
        def check(seg,take,who,**kw):
            n=take['take']
            return dict(passed=n!=0,issues=['vocal-sound'] if n==0 else [],start=0,end=.4,
                        similarity=[1,.89,.98,.92][n],mora=fs.kana_mora(seg['text']))
        take=self.mock(fs,'seg_take',side_effect=self.segment_take)
        self.mock(fs,'audit_segment',side_effect=check)
        joined=dict(qa(.667,reasons=['transcript-mismatch']),expected=self.line['text'],
                    expectedReading='ほわっ あ、ひおりちゃん？',transcript='フォア フォア ヒオリちゃん')
        full=self.mock(host,'qa_audio',return_value=joined)
        dest=self.root/'voice.wav'
        result=tts.fish(dest,self.line,self.voice)
        self.assertTrue(result['passed'])
        self.assertEqual(take.call_count,8)
        first=result['attempts'][0]
        self.assertEqual(first['advisory'],['joined-transcript-context'])
        self.assertEqual([p['take'] for p in first['segments']],[2,2])
        self.assertEqual([len(p['attemptDetails']) for p in first['segments']],[4,4])
        self.assertEqual(full.call_args.args[2],'ほわっ あ、ひおりちゃん？')
        self.assertTrue(dest.read_bytes())

    def test_contextual_advisory_requires_good_short_take_and_matching_body(self):
        joined=dict(qa(.667,reasons=['transcript-mismatch']),expected=self.line['text'],
                    expectedReading='ほわっ あ、ひおりちゃん？',transcript='フォア フォア ヒオリちゃん')
        parts=[dict(text='ほわっ',audit=dict(passed=True,similarity=.85,mora=3)),
               dict(text='あ、ひおりちゃん？',audit=dict(passed=True,similarity=.9,mora=6))]
        self.assertEqual(tts.fish_whole_issues(joined,parts,True),([],['joined-transcript-context']))
        edits=[dict(transcript='フォア フォア 意外な言葉'),dict(transcript='ほわっ あ、さくやちゃん'),
               dict(transcript='フォア ご視聴ありがとうございました。あ、ひおりちゃん'),
               dict(transcript='フォア あ、ひおりちゃん ご視聴ありがとうございました'),
               dict(humCount=1),dict(unexpectedVocalizations=[dict(type='trailing-hum')]),
               dict(peak=.02),dict(transcriptGate=dict(passed=False,reasons=['transcript-mismatch','sustained-clipping']))]
        for edit in edits:
            with self.subTest(edit=edit):
                issues,advisory=tts.fish_whole_issues({**joined,**edit},parts,True)
                self.assertTrue(issues)
                self.assertFalse(advisory)
        parts[0]['audit']['similarity']=.849
        self.assertEqual(tts.fish_whole_issues(joined,parts,True),(['transcript-mismatch','line-similarity'],[]))
        opaque_failure=dict(qa(),passed=False)
        self.assertEqual(tts.fish_whole_issues(opaque_failure,parts,True),(['whole-line-qa'],[]))

    def test_contextual_check_keeps_edits_outside_short_segment(self):
        parts=[dict(text=text,audit=dict(passed=True,similarity=1,mora=mora))
               for text,mora in [('かきくけこ',5),('ほわっ',3),('さしすせそ',5)]]
        joined=dict(qa(.7,reasons=['transcript-mismatch']),expectedReading='かきくけこ ほわっ さしすせそ',
                    transcript='かきくけこああああさしすせそ')
        self.assertEqual(tts.fish_whole_issues(joined,parts,True),([],['joined-transcript-context']))
        joined['transcript']='かきくけこああああさしすはひ'
        self.assertEqual(tts.fish_whole_issues(joined,parts,True),([],['joined-transcript-context']))
        joined['transcript']='かきくけこああああさしふへほ'
        self.assertEqual(tts.fish_whole_issues(joined,parts,True),(['transcript-mismatch','line-similarity'],[]))

    def test_forced_segment_take_cap(self):
        self.voice.update(takes=10,seed=42)
        counts=[]
        def acquire(s,who,speed,n,**kw):
            counts.append(n)
            return self.segment_take(s,who,speed,n,**kw)
        self.mock(fs,'seg_take',side_effect=acquire)
        self.mock(fs,'audit_segment',return_value=dict(passed=True,issues=[],start=0,end=.3,similarity=1,mora=4))
        self.mock(host,'qa_audio',return_value=qa())
        tts.fish(self.root/'forced.wav',self.line,self.voice)
        self.assertEqual(counts,[-344,-345,346,347,348,349,350,351]*2)

    def test_seg_take_drops_action_and_breath_tags_from_third_request(self):
        request=fish_audio.request_audio
        request.side_effect=None
        request.return_value=(self.audio/'seg/sample.wav').read_bytes()
        seg=dict(text='こんにちは。',tags=['excited, running','breathless'])
        takes=[fs.seg_take(seg,'mano',1,n) for n in range(4)]
        expected=['[excited, running] [breathless] こんにちは。']*2+['[excited] こんにちは。']*2
        self.assertEqual([call.args[0] for call in request.call_args_list],expected)
        self.assertEqual([take['request'] for take in takes],expected)
        self.assertEqual(len({take['file'] for take in takes}),4)
        self.assertTrue(all((fs.SEG/take['file']).stat().st_size>44 for take in takes))
        self.assertEqual(fs.seg_take(seg,'mano',1,2),takes[2])
        self.assertEqual(request.call_count,4)

    def test_retained_vocalization_fails_segment(self):
        take=dict(file='sample.wav')
        q=qa(vocals=[dict(type='trailing-hum',start=.45,end=.78)])
        q.update(wordTimes=[dict(text='ひおり',start=.02,end=.45)])
        with patch.object(fs,'qa',return_value=q), patch.object(fs,'sound_bounds',return_value=(0,.76)):
            seg=dict(text='ひおり',tags=[])
            self.assertIn('vocal-sound',fs.audit_segment(seg,take,'mano',retained_edges=True)['issues'])
            self.assertNotIn('vocal-sound',fs.audit_segment(seg,take,'mano')['issues'])
        with patch.object(fs,'qa',return_value=q), patch.object(fs,'sound_bounds',return_value=(0,.46)):
            self.assertNotIn('vocal-sound',fs.audit_segment(seg,take,'mano',retained_edges=True)['issues'])

    def test_type_error_with_historical_tags_and_numpy_breath(self):
        text='付箋には私だけとありましたし、ここは波風を立てず、丁寧にお返事しなくては。'
        line=dict(id='s02-2mwa',speaker='hiori',text=text)
        v=voice({},dict(speaker='hiori',sub={'ja':text},voice={'tags':'[stern] '+text,'engine':'fish','speed':.97}))
        self.mock(fish_v10,'take',return_value={'file':'sample.wav'})
        self.mock(fish_v10,'audit_take',return_value=dict(passed=True,issues=[],
                    breathyStretches=[dict(start=np.float64(2.34),end=np.float64(3.15),peakDb=-2.6)]))
        self.mock(host,'qa_audio',return_value=qa(.988))
        folder=model.directory('type-error',self.root)
        result,hit=tts.take(folder,'type-error-take',line,v,lambda msg:None)
        self.assertFalse(hit)
        self.assertNotIn('voiceQA',result)
        saved=model.read(folder/'takes/type-error-take/audit.json')
        self.assertEqual(saved['audit']['breathyStretches'][0]['start'],2.34)
        self.assertTrue(tts.take(folder,'type-error-take',line,v,lambda msg:None)[1])

    def test_nonsegmented_needs_listen_saves_whole_qa_and_word_times(self):
        line=dict(id='b01',speaker='mano',text='こんにちは。')
        v=voice({},dict(speaker='mano',sub={'ja':line['text']},voice={'engine':'fish','tags':'[warm] こんにちは。'}))
        self.mock(fish_v10,'take',return_value={'file':'sample.wav'})
        self.mock(fish_v10,'audit_take',return_value=dict(passed=False,issues=['take-qa'],similarity=.95))
        words=[dict(start=.1,end=.9,text='こんにちは')]
        result=dict(qa(vocals=[dict(type='trailing-hum')]),wordTimes=words)
        full=self.mock(host,'qa_audio',return_value=result)
        folder=model.directory('plain-needs-listen',self.root)
        measured,_=tts.take(folder,'failed-take',line,v,lambda msg:None)
        full.assert_called_once_with('sample.wav',line['text'],line['text'])
        saved=model.read(folder/'takes/failed-take/audit.json')
        self.assertEqual(saved['qa'],result)
        self.assertEqual(saved['attempts'][0]['qa'],result)
        self.assertTrue(saved['issues']==['take-qa','vocal-sound'] and not saved['passed'])
        self.assertEqual(measured['speechSegments'][0]['timingWords'],words)

    def start_scene(self,mode):
        folder=model.directory(mode,self.root)
        board=model.new(mode)
        board.update(mode=mode,silenceWindow=0,voiceEngine='fish')
        board['scenes']=[dict(id='s01',title='Room',beats=[
            dict(id='b01',speaker='mano',sub={'ja':self.line['text'],'zh':'是。'},
                 voice={'tags':self.voice['tags'],'takes':1}),
            dict(id='b02',speaker='mano',sub={'ja':'はい。','zh':'好。'}),
        ])]
        runner.initialize(folder,board,{})
        return folder

    def test_failed_takes_mix_and_wait_for_accept_in_semi_and_auto(self):
        self.mock(fs,'seg_take',side_effect=self.segment_take)
        self.mock(fs,'audit_segment',return_value=dict(passed=True,issues=[],start=0,end=.4,similarity=1,mora=5))
        self.mock(fish_v10,'take',return_value={'file':'sample.wav'})
        self.mock(fish_v10,'audit_take',return_value=dict(passed=True,issues=[]))
        self.mock(host,'qa_audio',side_effect=lambda name,text,reading: (
            qa(vocals=[dict(type='internal-vocal',start=.1,end=.5)]) if '……' in text else qa()))
        export=self.mock(render,'export')
        self.mock(router,'background',side_effect=lambda fn,*a:fn(*a))
        for mode in ('semi','auto'):
            with self.subTest(mode=mode):
                folder=self.start_scene(mode)
                mixed=[]
                def mix(project,path):
                    mixed.extend([l for s in project['scenes'] for l in s['lines']])
                    path.write_bytes((self.audio/'sample.wav').read_bytes())
                with patch.object(audio_tools,'mix_project',side_effect=mix):
                    state=runner.run(folder,stages=['voice','align','preview','mix'])
                self.assertEqual(state['blocked'],0)
                self.assertEqual(state['release']['s01']['status'],'needs-listen')
                self.assertTrue(all(l.get('audio') for l in mixed))
                self.assertEqual(runner.state_of(folder)['scenes']['s01']['mix']['status'],'done')
                [ticket]=router.tickets(folder,True)
                self.assertEqual(ticket['status'],'waiting-user')
                self.assertEqual(ticket['text'],'这句配音自检没过，请听一下')
                self.assertEqual(ticket['scope'],dict(scene='s01',beat='b01'))
                self.assertEqual(ticket['candidates'],['accept','revoice','script'])
                self.assertEqual(ticket['preview']['audio'],mixed[0]['audio'])
                self.assertEqual(ticket['preview']['issues'],['vocal-sound'])
                audit=model.read(folder/'takes'/ticket['takeKey']/'audit.json')
                self.assertEqual(len(audit['attempts']),5)
                self.assertEqual(len(audit['attempts'][0]['segments'][0]['attemptDetails']),1)
                self.assertIn('internal-vocal',next((folder/'runs/errors').glob('*voice*')).read_text('utf-8'))
                workflow_state=router.workflow.finish(folder)
                self.assertEqual(workflow_state['release']['s01']['status'],'needs-listen')
                export.assert_not_called()
                with self.assertRaises(ValueError):
                    api.request('POST','approve',dict(id=mode,scene='s01'),self.root)
                accept=dict(action='accept') if mode=='semi' else dict(action='route',assignee='accept')
                reply=api.request('POST','ticket/resolve',dict(id=mode,ticket=ticket['id'],**accept),self.root)
                self.assertEqual(reply['ticket']['status'],'applied')
                self.assertEqual(runner.summary(folder)['release']['s01']['status'],'released')
                export.assert_called_once_with(folder)
                export.reset_mock()

    def listening_ticket(self,mode='semi'):
        self.mock(fs,'seg_take',side_effect=self.segment_take)
        self.mock(fs,'audit_segment',return_value=dict(passed=True,issues=[],start=0,end=.4,similarity=1,mora=5))
        self.mock(fish_v10,'take',return_value={'file':'sample.wav'})
        self.mock(fish_v10,'audit_take',return_value=dict(passed=True,issues=[]))
        self.mock(audio_tools,'mix_project',side_effect=lambda project,path:path.write_bytes((self.audio/'sample.wav').read_bytes()))
        quality=self.mock(host,'qa_audio',side_effect=lambda name,text,reading: (
            qa(vocals=[dict(type='internal-vocal',start=.1,end=.5)]) if '……' in text else qa()))
        self.mock(router,'background',side_effect=lambda fn,*a:None if fn is router.timer else fn(*a))
        self.mock(render,'export')
        folder=self.start_scene(mode)
        runner.run(folder,stages=['voice','align','preview','mix'])
        [ticket]=router.tickets(folder,True)
        return folder,ticket,quality

    def test_ticket_script_route_revoices_edited_japanese(self):
        folder,ticket,quality=self.listening_ticket()
        path='scenes/s01/beats/b01/'
        new_text='灯織ちゃん、おはよう。'
        change=dict(by='gemini',reason='rewrite',ops=[
            dict(op='unset',path=path+'voice/tags'),dict(op='set',path=path+'sub/ja',value=new_text)])
        def propose(folder,stage,sid,*args,**kw):
            return (change if stage=='script' else dict(by='gemini',reason='offline',ops=[]),{})
        request=dict(id='semi',ticket=ticket['id'],action='route',assignee='script')
        with patch.object(router.workflow,'proposal',side_effect=propose) as proposal:
            api.request('POST','ticket/resolve',request,self.root)
            self.assertEqual(proposal.call_args.args[3]['scope'],ticket['scope'])
            [preview]=router.tickets(folder,True)
            self.assertEqual(preview['status'],'preview')
            self.assertEqual(preview['preview']['audio'],ticket['preview']['audio'])
            api.request('POST','ticket/resolve',{**request,'action':'accept'},self.root)
        [closed]=router.tickets(folder)
        self.assertEqual((closed['id'],closed['status'],closed['note']),(ticket['id'],'applied','候选已过期'))
        current=model.read(folder/'takes/measured.json')['b01']
        self.assertNotEqual(current['audioFingerprint'],ticket['takeKey'])
        self.assertNotIn('voiceQA',current)
        self.assertIn(new_text,[call.args[1] for call in quality.call_args_list])
        self.assertEqual(runner.summary(folder)['release']['s01']['status'],'released')

    def test_ticket_revoice_updates_same_ticket_then_closes_it_on_pass(self):
        folder,ticket,quality=self.listening_ticket('auto')
        request=dict(id='auto',ticket=ticket['id'],action='route',assignee='revoice')
        api.request('POST','ticket/resolve',request,self.root)
        [waiting]=router.tickets(folder)
        self.assertEqual((waiting['id'],waiting['status']),(ticket['id'],'waiting-user'))
        self.assertNotEqual(waiting['takeKey'],ticket['takeKey'])
        self.assertNotEqual(waiting['preview']['audio'],ticket['preview']['audio'])
        self.assertEqual(runner.summary(folder)['release']['s01']['status'],'needs-listen')
        quality.side_effect=None
        quality.return_value=qa()
        api.request('POST','ticket/resolve',request,self.root)
        [closed]=router.tickets(folder)
        self.assertEqual((closed['id'],closed['status'],closed['note']),(ticket['id'],'applied','新录音已通过自检'))
        self.assertFalse(any(e['msg']=='候选已过期' for e in events.since(folder)))
        current=model.read(folder/'takes/measured.json')['b01']
        self.assertNotEqual(current['audioFingerprint'],waiting['takeKey'])
        self.assertNotIn('voiceQA',current)
        self.assertTrue((folder/'takes'/ticket['takeKey']/'audio.wav').is_file())
        self.assertEqual(runner.summary(folder)['release']['s01']['status'],'released')

    def cli_ticket(self,folder,*args):
        output=StringIO()
        with patch.object(router,'background') as background, redirect_stdout(output):
            self.assertEqual(cli.main([args[0],folder.name,*args[1:]],self.root),0)
            background.assert_not_called()
        return json.loads(output.getvalue())

    def test_cli_revoice_returns_completed_ticket_in_same_thread(self):
        folder,ticket,quality=self.listening_ticket()
        threads=[]
        def passing_qa(*args):
            threads.append(threading.get_ident())
            return qa()
        quality.side_effect=passing_qa
        result=self.cli_ticket(folder,'resolve',ticket['id'],'route','--assignee','revoice')
        self.assertEqual(threads,[threading.get_ident()])
        self.assertEqual((result['id'],result['status'],result['note']),
                         (ticket['id'],'applied','新录音已通过自检'))
        self.assertEqual(result,model.select(router.tickets(folder),ticket['id']))
        current=model.read(folder/'takes/measured.json')['b01']
        self.assertNotEqual(current['audioFingerprint'],ticket['takeKey'])
        self.assertNotIn('voiceQA',current)

    def test_cli_fast_ticket_waits_for_voice_work(self):
        folder,ticket,quality=self.listening_ticket()
        quality.side_effect=None
        quality.return_value=qa()
        result=self.cli_ticket(folder,'ticket','重配','--scene','s01','--beat','b01')
        self.assertEqual(result['status'],'applied')
        self.assertEqual(model.select(router.tickets(folder),ticket['id'])['status'],'applied')

    def test_cli_revoice_exception_keeps_previous_audio_and_reports_real_error(self):
        folder,ticket,quality=self.listening_ticket()
        quality.side_effect=RuntimeError("can't register atexit after shutdown")
        failed=self.cli_ticket(folder,'resolve',ticket['id'],'route','--assignee','revoice')
        self.assertEqual((failed['id'],failed['status']),(ticket['id'],'failed'))
        self.assertEqual(failed['note'],"RuntimeError: can't register atexit after shutdown")
        self.assertEqual(failed['takeKey'],ticket['takeKey'])
        self.assertEqual(failed['preview'],ticket['preview'])
        self.assertEqual(model.read(folder/'takes/measured.json')['b01']['audioFingerprint'],ticket['takeKey'])
        self.assertEqual(runner.summary(folder)['release']['s01']['status'],'needs-listen')

    def test_cli_revoice_cancellation_restores_listening_candidate(self):
        folder,ticket,quality=self.listening_ticket()
        voice_before=runner.state_of(folder)['beats']['b01']['voice']
        def cancel_during_qa(*args):
            result=worker.submit(control.cancel,folder).result(timeout=5)
            self.assertEqual(len(result['cancelled']),1)
            return qa()
        with ThreadPoolExecutor(max_workers=1) as worker:
            quality.side_effect=cancel_during_qa
            failed=self.cli_ticket(folder,'resolve',ticket['id'],'route','--assignee','revoice')
        self.assertEqual((failed['status'],failed['note']),('failed','Cancelled: 已取消'))
        self.assertEqual(runner.state_of(folder)['beats']['b01']['voice'],voice_before)
        self.assertEqual(model.read(folder/'takes/measured.json')['b01']['audioFingerprint'],ticket['takeKey'])

    def test_http_revoice_returns_before_the_background_worker_runs(self):
        folder,ticket,quality=self.listening_ticket()
        quality.side_effect=None
        quality.return_value=qa()
        quality.reset_mock()
        request=dict(id=folder.name,ticket=ticket['id'],action='route',assignee='revoice')
        with patch.object(router,'background') as background:
            result=api.request('POST','ticket/resolve',request,self.root)['ticket']
            self.assertEqual(result['status'],'routing')
            background.assert_called_once_with(router.work,folder,ticket['id'])
            quality.assert_not_called()
            worker,*args=background.call_args.args
        self.assertEqual(worker(*args)['status'],'applied')
        quality.assert_called_once()

    def test_same_key_voice_rerun_clears_old_measured_qa(self):
        folder,ticket,_=self.listening_ticket()
        measured=model.read(folder/'takes/measured.json')['b01']
        measured.pop('voiceQA')
        state=runner.state_of(folder)
        state['beats']['b01']['voice']['status']='pending'
        model.write(folder/'state.json',state)
        with patch.object(tts,'take',return_value=(measured,False)) as take:
            runner.run(folder,dict(scene='s01',beats=['b01']),stages=['voice'])
        self.assertEqual(take.call_args.args[1],ticket['takeKey'])
        self.assertNotIn('voiceQA',model.read(folder/'takes/measured.json')['b01'])
        self.assertEqual(model.select(router.tickets(folder),ticket['id'])['note'],'新录音已通过自检')
