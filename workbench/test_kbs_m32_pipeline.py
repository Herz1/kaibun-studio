"""Offline M3.2 creative input, casting, and revision regressions."""
from contextlib import redirect_stdout,redirect_stderr
from copy import deepcopy
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch as mock

import fish_audio
from kbs import cli,creative
from kbs.agents import contracts,prompts
from kbs.pipeline import ai_state,graph,runner
from kbs.rules import casting,resolve
from kbs.sb import history,model,patch
from speech_readings import CONTEXT,EXTENDED,NAMES,normalize_reading


class Workspace(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)

    def board(self):
        folder=model.directory('m32-offline',self.root)
        board=model.new(folder.name)
        board['scenes']=[dict(id='s01',title='Scene',beats=[
            dict(id='b01',speaker='mano',sub=dict(ja='はい。',zh='好。'),_src={'sub':'gemini'})
        ])]
        runner.initialize(folder,board,{})
        return folder,board

    def cli(self,*args):
        stdout,stderr=StringIO(),StringIO()
        with redirect_stdout(stdout),redirect_stderr(stderr):
            status=cli.main(list(args),self.root)
        return status,stdout.getvalue(),stderr.getvalue()


class CreativeBrief(Workspace):
    def test_every_source_creates_a_valid_brief(self):
        draft=self.root/'draft.txt'
        draft.write_text('机の上には一冊の本があった。',encoding='utf-8')
        cases={
            'owned_draft': ['--draft',str(draft),'--rights-confirmed'],
            'user_idea': ['--idea','劇場の待ち合わせ'],
            'gemini_original': ['--propose-count','6'],
            'community_inspiration': ['--inspiration','group perspectives','--variation','A missing prop links three separate rehearsals.'],
            'au_hypothesis': ['--au-fact','agency','--au-rule','The rehearsal is outdoors.','--au-reason','The hall is occupied.'],
            'crossover': ['--crossover','orig-city','--meeting-rule','They meet in a station.','--world-constraint','No magic.'],
            'technical_benchmark': ['--benchmark','Subtitle page timing'],
        }
        self.assertEqual(set(cases),set(creative.MODES))
        for source,arguments in cases.items():
            with self.subTest(source=source):
                name=source.replace('_','-')
                status,_,stderr=self.cli('new',name,'--mode','manual','--source',source,*arguments)
                self.assertEqual(status,0,stderr)
                intake=model.read(model.directory(name,self.root)/'brief.json')
                value=creative.validate(intake['creativeBrief'])
                self.assertEqual(value['source_mode'],source)
                self.assertEqual(value['schema_version'],'1.0')
                damaged=deepcopy(value)
                damaged['approval']['external_release_allowed']=True
                with self.assertRaises(ValueError):
                    creative.validate(damaged)

    def test_requires_rights_before_reading_the_draft(self):
        code,_,stderr=self.cli('new','no-rights','--source','owned_draft','--draft',str(self.root/'missing'))
        self.assertEqual(code,1)
        self.assertIn('--rights-confirmed',stderr)
        self.assertFalse(model.directory('no-rights',self.root).exists())

    def test_schema_checks_mode_specific_required_fields(self):
        cases={'community_inspiration':['--inspiration','met a traveler'],
               'au_hypothesis':['--au-fact','agency','--au-rule','move'],
               'crossover':['--crossover','new-world']}
        for source,arguments in cases.items():
            with self.subTest(source=source):
                code,_,stderr=self.cli('new','missing-mode-field','--mode','manual','--source',source,*arguments)
                self.assertEqual(code,1)
                self.assertTrue(stderr)

    def test_owned_markup_keeps_stable_locks_and_adopts_without_writer(self):
        draft=self.root/'owned.kbs.txt'
        raw='# Original\n== 事務所\n真乃: 灯織ちゃん、またね。 || 灯织，回头见。\n'.encode()
        draft.write_bytes(raw)
        ids=[]
        with mock.object(contracts,'ask',side_effect=AssertionError('unexpected writer')):
            for name in ('owned-first','owned-second'):
                code,_,stderr=self.cli('new',name,'--source','owned_draft','--draft',str(draft),'--rights-confirmed')
                self.assertEqual(code,0,stderr)
                folder=model.directory(name,self.root)
                board=model.read(folder/'storyboard.json')
                beat=board['scenes'][0]['beats'][0]
                ids.append(beat['id'])
                self.assertEqual(beat['sub'],{'ja':'灯織ちゃん、またね。','zh':'灯织，回头见。'})
                self.assertEqual(set(beat['_lock']),{'speaker','sub.ja','sub.zh'})
                result=runner.run(folder,stages=['outline','script'],dry_run=True)
                self.assertEqual(result['plan'],[])
                runner.run(folder,stages=['outline','script'])
                self.assertEqual(runner.state_of(folder)['scenes']['s01']['script']['status'],'done')
        self.assertEqual(ids[0],ids[1])
        self.assertEqual(draft.read_bytes(),raw)

    def test_owned_bilingual_uses_native_importer(self):
        draft=self.root/'bilingual.md'
        draft.write_text('# 原稿\n\n### 第一步\n\n- **真乃（日语语音）**：おはよう。\n  - **【中文对照】**：早上好。\n',encoding='utf-8')
        code,_,stderr=self.cli('new','owned-bilingual','--mode','manual','--source','owned_draft',
                               '--draft',str(draft),'--rights-confirmed','--draft-format','bilingual')
        self.assertEqual(code,0,stderr)
        beat=model.read(model.directory('owned-bilingual',self.root)/'storyboard.json')['scenes'][0]['beats'][0]
        self.assertEqual(beat['sub'],{'ja':'おはよう。','zh':'早上好。'})
        self.assertIn('sub.ja',beat['_lock'])


class MediaInputs(Workspace):
    def test_sampling_and_retake_migrate_only_from_matching_historical_inputs(self):
        folder,board=self.board()
        scope={'scene':'s01'}
        before=ai_state.context(folder)
        scene=board['scenes'][0]
        beat=scene['beats'][0]
        before_voice=graph.keys(board,scene,beat)['voice']
        for stage in graph.AI_CONTRACTS:
            local={'scene':'production'} if stage=='outline' else scope
            key=graph.ai_inputs(stage,*before,local,legacy_voice=True)
            state=runner.state_of(folder)
            row=runner.cell(state,local,stage)
            row.update(status='done',key=key,inputKey=key,version=contracts.version(graph.AI_CONTRACTS[stage]))
            model.write(folder/'state.json',state)
        edit=dict(by='human',reason='retake',ops=[
            dict(op='set',path='scenes/s01/beats/b01/voice/'+field,value=value)
            for field,value in (('seed',430001),('takes',3),('temperature',.7),('topP',.9))])
        self.assertFalse(patch.apply_patch(folder,edit)['rejected'])
        after=ai_state.context(folder)
        scene=after[0]['scenes'][0]
        self.assertNotEqual(before_voice,graph.keys(after[0],scene,scene['beats'][0])['voice'])
        self.assertEqual(prompts.creative_beat(beat,{}),prompts.creative_beat(scene['beats'][0],{
            'voice.seed':{'value':430001},'voice.temperature':{'value':.7}}))
        for stage in graph.AI_CONTRACTS:
            local={'scene':'production'} if stage=='outline' else scope
            self.assertEqual(graph.ai_inputs(stage,*before,local),graph.ai_inputs(stage,*after,local))
            state=runner.state_of(folder)
            runner.cell(state,local,stage).update(inputKey=graph.ai_inputs(stage,*before,local,legacy_voice=True))
            model.write(folder/'state.json',state)
        self.assertFalse(runner.run(folder,stages=list(graph.AI_CONTRACTS),dry_run=True)['plan'])
        scene['beats'][0]['sub']['ja']='違います。'
        state=runner.state_of(folder)
        ai_state.migrate(folder,state,after)
        self.assertNotEqual(state['scenes']['s01']['direct']['inputKey'],graph.ai_inputs('direct',*after,scope))

    def test_passers_are_stable_and_explicit_roles_win(self):
        folder,board=self.board()
        scene=board['scenes'][0]
        line={**scene['beats'][0],'speaker':'passerby','actorId':'clerk-A'}
        wanted=casting.SETTINGS['passerbyPool'][int(sha256(b'clerk-A').hexdigest(),16)%4]
        self.assertEqual(resolve.voice(board,line,'fish')['character'],wanted)
        self.assertEqual(resolve.voice(board,{**line,'id':'b02'},'fish')['character'],wanted)
        self.assertEqual(resolve.voice(board,{**line,'speaker':'passerby_male_calm'},'fish')['character'],
                         'passerby_male_calm')
        self.assertEqual(resolve.voice(board,{**line,'speaker':'narrator'},'fish')['character'],'narrator')
        self.assertEqual(resolve.voice(board,{**line,'actorId':''},'fish')['character'],'passerby')
        self.assertEqual(fish_audio.FISH_MODEL,'s2.1-pro-free')
        roles = ['narrator', 'producer', 'president', *casting.SETTINGS['passerbyPool']]
        local = {role: format(i, '032x') for i, role in enumerate(roles, 1)}
        model.write(self.root/'voices.local.json', local)
        with mock.object(fish_audio, 'ROOT', self.root):
            refs = fish_audio.voice_ids()
        self.assertEqual({role: refs[role] for role in roles}, local)



class Revisions(Workspace):
    def test_verify_read_only_and_detects_tampered_snapshot(self):
        folder,board=self.board()
        model.write(folder/'history/legacy.json',board)
        # Use an old timestamp to match the production snapshot naming scheme.
        (folder/'history/legacy.json').rename(folder/'history/1000000000000000000-aaaaaaaa.json')
        for title in ('Second','Third'):
            result=patch.apply_patch(folder,dict(by='human',reason=title,ops=[dict(op='set',path='title',value=title)]))
            self.assertFalse(result['rejected'])
        checked=history.verify(folder)
        self.assertTrue(checked['ok'],checked)
        self.assertEqual((checked['legacySnapshots'],checked['verifiedRevisions']),(1,2))
        snapshots=history.snapshots(folder)
        first,second=map(history.manifest_path,snapshots[1:])
        self.assertEqual(model.read(second)['previous_manifest_sha256'],sha256(first.read_bytes()).hexdigest())
        tracked={p:p.stat().st_mtime_ns for p in folder.rglob('*') if p.is_file()}
        code,stdout,_=self.cli('verify-history',folder.name)
        self.assertEqual(code,0,stdout)
        self.assertEqual(tracked,{p:p.stat().st_mtime_ns for p in folder.rglob('*') if p.is_file()})
        snapshots[1].write_bytes(snapshots[1].read_bytes()+b' ')
        code,stdout,_=self.cli('verify-history',folder.name)
        self.assertEqual(code,1)
        self.assertIn('before_sha256 mismatch',json.loads(stdout)['errors'][0])
        with self.assertRaisesRegex(ValueError,'快照与修订清单不一致'):
            patch.rollback(folder,snapshots[1].stem)

    def test_missing_new_manifest_cannot_become_legacy(self):
        folder,_=self.board()
        result=patch.apply_patch(folder,dict(by='human',reason='rename',ops=[dict(op='set',path='title',value='Renamed')]))
        history.manifest_path(folder/'history'/(result['revision']+'.json')).unlink()
        self.assertFalse(history.verify(folder)['ok'])


class Readings(unittest.TestCase):
    def test_additions_preserve_existing_entries_and_numeric_context(self):
        for surface in EXTENDED.keys()|NAMES.keys():
            expected=surface.replace('摩美美','まみみ')
            for key,value in sorted(EXTENDED.items(),key=lambda x:-len(x[0])):
                expected=expected.replace(key,value)
            for pattern,value in CONTEXT:
                expected=re.sub(pattern,value,expected)
            with self.subTest(surface=surface):
                self.assertEqual(normalize_reading(surface,extended=True),expected)
        self.assertEqual(normalize_reading('田中 摩美々と天井 努',extended=True),'たなかまみみとあまいつとむ')
        self.assertEqual(normalize_reading('２８３プロと283事務所',extended=True),'つばさプロとつばさじむしょ')
        self.assertEqual(normalize_reading('２８３プロデューサーと283人',extended=True),'２８３プロデューサーと283人')
        self.assertEqual(normalize_reading('２８３プロと天井 努'),'２８３プロと天井 努')
