"""以作品锁短事务提交结果，配音期间允许编辑与查阅。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import time
import os
import uuid

from kbs.sb import model,compile
from kbs.rules.resolve import voice
from . import ai_state,events,graph,control,diagnostics
from kbs.agents import tts


def state_of(folder):
    return model.read(folder/'state.json',{'beats':{},'scenes':{},'engines':{}})


def cell(state,scope,stage):
    rows=state['beats'] if 'beat' in scope else state['scenes']
    return rows.setdefault(scope.get('beat',scope['scene']),{}).setdefault(stage,{'status':'pending'})


def mark(folder,state,scope,stage,status,key,msg,agent='rule',*,task=None,**fields):
    storage_key=ai_state.stage_name(stage,scope)
    row=cell(state,scope,storage_key)
    updated=dict(status=status,key=key,msg=msg,**fields)
    if task is not None:
        updated['task']=task
    if row==updated:
        return
    row.clear()
    row.update(updated)
    model.write(folder/'state.json',state)
    events.emit(folder,scope,stage,status,msg,agent,1 if status=='done' else 0)


def update_gate(folder, state, scene, reset=False):
    """按全场对齐状态开始计时，编辑后从新的可播版本重新计时。"""
    ready = bool(scene['beats']) and all(
        state['beats'].get(b['id'], {}).get('align', {}).get('status') == 'done'
        for b in scene['beats'])
    review=any(state['beats'].get(b['id'],{}).get('voice',{}).get('status')=='needs-listen'
               for b in scene['beats'])
    status = ('needs-listen' if review else 'playable') if ready else 'drafting'
    gates = state.setdefault('gates', {})
    if reset or gates.get(scene['id']) != status:
        gates[scene['id']] = status
        model.write(folder/'state.json', state)
        events.emit(folder, {'scene':scene['id']}, 'gate', status, '依据本场字幕对齐状态放行')


def initialize(folder,sb,measured):
    with model.guard(folder):
        if (folder.parent.parent/'projects'/(sb['id']+'.json')).exists() and not (folder/'storyboard.json').exists():
            raise ValueError('同名旧工程受到保护')
        state={'beats':{},'scenes':{},'engines':{}}
        state['engines'] = {bid:d['audioProvider'] for bid,d in measured.items()
                            if d.get('audio') and d.get('audioProvider') in ('fish','irodori','fake')}
        inventory=graph.inventory(sb,state['engines'])
        for (scene,beat),keys in inventory.items():
            scope={'scene':scene,**({'beat':beat} if beat else {})}
            data=measured.get(beat,{})
            if data.get('audio'):
                model.write(folder/'takes'/keys['voice']/'imported.json',data)
            for stage,key in keys.items():
                done=stage in ('script','preview') or stage=='direct' and sb['mode']=='manual' or (
                    stage=='voice' and data.get('audio') or stage=='align' and data.get('captionCues'))
                cell(state,scope,stage).update(status='done' if done else 'pending',key=key)
        model.write(folder/'takes/measured.json',measured)
        model.write(folder/'state.json',state)
        model.write(folder/'storyboard.json',sb)
        compile.publish(folder,sb,measured)
        events.emit(folder,{},'import','done','分镜已编译')
        for scene in sb['scenes']:
            update_gate(folder, state, scene)


def refresh(folder,sb,stale,edited=(),*,retake_scope=None):
    from kbs import router
    state=state_of(folder)
    units=graph.inventory(sb,state['engines'])
    measured=model.read(folder/'takes/measured.json',{})
    current={bid for _,bid in units if bid}
    for row in (measured,state['beats'],state['engines']):
        for bid in set(row)-current:
            del row[bid]
    for sid in set(state['scenes'])-{'production'}-{s['id'] for s in sb['scenes']}:
        del state['scenes'][sid]
    for change in stale:
        scope,stage=change['scope'],change['stage']
        bid=scope.get('beat')
        key=units[scope['scene'],bid][stage]
        if stage=='voice':
            measured.pop(bid,None)
        if stage=='align' and bid in measured:
            for name in ('captionCues','captionAlignment'):
                measured[bid].pop(name,None)
        if stage not in ('preview','script'):
            mark(folder,state,scope,stage,'stale',key,'分镜输入已变更')
    model.write(folder/'takes/measured.json',measured)
    compile.publish(folder,sb,measured)
    for change in stale:
        scope,stage=change['scope'],change['stage']
        if stage in ('preview','script'):
            mark(folder,state,scope,stage,'done',units[scope['scene'],scope['beat']][stage],'实时分镜已编译')
    model.write(folder/'state.json',state)
    scopes={b['id']:{'scene':s['id'],'beat':b['id']} for s in sb['scenes'] for b in s['beats']}
    for ticket in router.tickets(folder,True):
        if ticket['intent']=='voice-qa' and ticket['scope']!=retake_scope:
            scope=ticket['scope']
            bid=scope['beat']
            current_scope=scopes.get(bid)
            update=measured.get(bid,{})
            same_take=update.get('voiceQA',{}).get('takeKey')==ticket['takeKey']
            if scope!=current_scope or not same_take:
                router.save(folder,ticket,'applied',note='候选已过期')
                if current_scope and same_take:
                    router.voice_review(folder,current_scope,update)
    for scene in sb['scenes']:
        if scene['id'] in edited:
            update_gate(folder, state, scene, reset=True)


def align(line,data,pages):
    from local_caption_pairs import pairs_for
    from semantic_caption_timing import caption_plan
    if not data.get('audio'):
        raise ValueError('等待录音')
    full={**line,**data,'duration':data['audioDuration']+line.get('postGap',0)}
    pairs=pairs_for(full,[p['zh'] for p in pages] if isinstance(pages,list) else None)
    cues,audit=caption_plan(full,pairs)
    return dict(captionCues=cues,captionAlignment={'version':audit['version'],'review':audit,'units':pairs})


def run_beat(folder,sid,bid,engine,stages,force=False,reuse=True):
    scope={'scene':sid,'beat':bid}
    for stage in graph.STAGES[:-1]:
        if stage not in stages:
            continue
        try:
            if run_beat_stage(folder,sid,bid,engine,stage,scope,force,reuse) is False:
                return
        except control.Cancelled:
            raise
        except Exception as exc:
            msg=diagnostics.record(folder,stage,scope,exc)
            events.emit(folder,scope,stage,'failed',msg)
            raise


def reusable(row,key,*,audio=True):
    return row.get('status') in ('done','needs-listen') and row.get('key')==key and audio


def plan_media(folder,sb,scene,beats,state,measured,units,stages,engine,force):
    """Describe eligible media work against the saved inputs."""
    plan=[]
    sid=scene['id']
    aligned={b['id']:state['beats'].get(b['id'],{}).get('align',{}).get('status')=='done' for b in scene['beats']}
    will_change_audio=False
    for beat in beats:
        bid=beat['id']
        scope={'scene':sid,'beat':bid}
        rows=state['beats'].get(bid,{})
        voice_keys=graph.keys(sb,scene,beat,engine)
        keys=graph.keys(sb,scene,beat,engine or state['engines'].get(bid))
        audio=bool(measured.get(bid,{}).get('audio'))
        voice_changes=False
        for stage in graph.STAGES[:-1]:
            if stage not in stages:
                continue
            row=rows.get(stage,{})
            key=voice_keys[stage] if stage=='voice' else keys[stage]
            reason=row.get('status','pending') if row.get('key') in (None,key) else '输入键已变'
            if stage=='voice':
                kept=reusable(row,key,audio=audio) and not force
                if kept and row['status']=='done':
                    continue
                reason='复用待听候选' if kept else '显式重配' if force else reason
                voice_changes=not kept
                will_change_audio |= voice_changes
            elif not voice_changes and reusable(row,key):
                continue
            elif stage=='align':
                if not audio and not voice_changes:
                    continue
                aligned[bid]=True
            if voice_changes and stage=='preview':
                reason='录音将更新'
            plan.append(dict(stage=stage,scope=scope,reason=reason))
    if 'mix' in stages and beats and all(aligned.values()):
        key=units[sid,None]['mix']
        row=state['scenes'].get(sid,{}).get('mix',{})
        if will_change_audio or not reusable(row,key) or not (folder/'mix'/sid/(key+'.wav')).is_file():
            plan.append(dict(stage='mix',scope={'scene':sid},reason='音轨将更新' if will_change_audio else '本场混音待更新'))
    return plan


def run_beat_stage(folder,sid,bid,engine,stage,scope,force,reuse=True):
    with model.guard(folder):
        sb=model.read(folder/'storyboard.json')
        sc=next((s for s in sb['scenes'] if s['id']==sid),None)
        b=next((b for b in (sc or {}).get('beats',[]) if b['id']==bid),None)
        if b is None:
            return False
        state=state_of(folder)
        data=model.read(folder/'takes/measured.json',{})
        v=voice(sb,b,engine)
        v['samplingExplicit']=any(k in b.get('voice',{}) or k in (sb.get('cast',{}).get(b['speaker'],{}).get('voice') or {})
                                  for k in ('temperature','topP'))
        current_engine=engine if stage=='voice' or engine else state['engines'].get(bid)
        keys=graph.keys(sb,sc,b,current_engine)
        row=cell(state,scope,stage)
        key=keys[stage]
        forced = force and stage=='voice'
        if forced:
            from copy import deepcopy
            candidate=deepcopy(b)
            # 即便已改回上次的设置，新请求也必须获得独立候选。
            seeds=folder/'takes/sequence.json'
            seed=max(model.read(seeds,430000),int(v.get('seed',430000)))+1
            model.write(seeds,seed)
            candidate.setdefault('voice',{})['seed']=seed
            v['seed']=candidate['voice']['seed']
            key=graph.keys(sb,sc,candidate,current_engine)[stage]
            previous_voice=dict(row)
            previous_engine=state['engines'].get(bid)
        if stage=='voice' and row.get('key')!=key and not forced:
            data.pop(bid,None)
            model.write(folder/'takes/measured.json',data)
            for dep in ('align','preview','mix'):
                target=scope if dep!='mix' else {'scene':sid}
                cell(state,target,dep)['status']='stale'
            compile.publish(folder,sb,data)
        if stage=='voice':
            state['engines'][bid]=v['engine']
        if reusable(row,key,audio=stage!='voice' or bool(data.get(bid,{}).get('audio'))) and not forced:
            if stage=='voice' and row['status']=='needs-listen':
                from kbs import router
                if not any(t['intent']=='voice-qa' and t['scope']==scope and t['takeKey']==key
                           for t in router.tickets(folder,True)):
                    router.voice_review(folder,scope,data[bid])
            return
        if stage=='align' and not data.get(bid,{}).get('audio'):
            mark(folder,state,scope,stage,'blocked',key,'等待录音')
            return
        if stage in ('script','direct','preview'):
            if stage=='preview':
                compile.publish(folder,sb,data)
            mark(folder,state,scope,stage,'done',key,'已编译' if stage=='preview' else '已确认')
            return
        if row['status']=='running':
            mark(folder,state,scope,stage,'pending',key,'恢复上次中断的任务')
        mark(folder,state,scope,stage,'running',key,'开始'+stage,v['engine'] if stage=='voice' else 'rule')
        if stage in ('voice','align'):
            update_gate(folder, state, sc)
        line=compile.beat_line(sb,sc,b,data.get(bid,{}))[0]
    failure=None
    try:
        if stage=='voice':
            imported=model.read(folder/'takes'/key/'imported.json')
            if imported is not None:
                update,hit=imported,True
            else:
                notify=lambda msg:events.emit(folder,scope,stage,'pending',msg,v['engine'])
                take_v=v if (reuse and not forced) else {**v,'_voiceReuse':False}
                update,hit=tts.take(folder,key,line,take_v,notify)
            msg='命中录音缓存' if hit else '录音自检通过'
        else:
            update=align(line,data.get(bid,{}),b['sub'].get('pages'))
            msg='字幕已对齐'
        if forced:
            control.checkpoint()
        status='needs-listen' if stage=='voice' and update.get('voiceQA') else 'done'
        if status=='needs-listen':
            msg='录音待听：'+', '.join(update['voiceQA']['issues'])
            record=model.read(folder/'takes'/key/'audit.json',{})
            diagnostics.record(folder,stage,scope,ValueError(msg),
                               details=json.dumps(record,ensure_ascii=False,indent=2))
    except (control.Cancelled,KeyboardInterrupt,SystemExit):
        with model.guard(folder):
            state=state_of(folder)
            running=state['beats'].get(bid,{}).get(stage,{})
            if running.get('status')=='running' and running.get('key')==key:
                if forced and data.get(bid,{}).get('audio'):
                    restore_voice(folder,state,scope,previous_voice,previous_engine)
                    update_gate(folder,state,sc)
                else:
                    mark(folder,state,scope,stage,"pending",key,"已取消等待")
        raise
    except Exception as exc:
        failure=exc
        update={}
        msg=diagnostics.record(folder,stage,scope,exc)
        status='blocked' if stage=='voice' else 'failed'
    with model.guard(folder):
        current=model.read(folder/'storyboard.json')
        scene=next((s for s in current['scenes'] if s['id']==sid),None)
        beat=next((b for b in (scene or {}).get('beats',[]) if b['id']==bid),None)
        if not beat or graph.keys(current,scene,beat,current_engine)[stage]!=keys[stage]:
            events.emit(folder,scope,stage,'stale','输入已变，本次结果仅作缓存')
            return False
        state=state_of(folder)
        data=model.read(folder/'takes/measured.json',{})
        has_previous=bool(data.get(bid,{}).get('audio'))
        usable=status in ('done','needs-listen')
        if forced and has_previous and (not usable or status=='needs-listen' and previous_voice['status']=='done'):
            restore_voice(folder,state,scope,previous_voice,previous_engine)
            update_gate(folder,state,scene)
            events.emit(folder,scope,'retake','failed',msg,v['engine'])
            if failure is not None:
                raise failure
            raise ValueError('重配未过自检，保留当前录音')
        if forced and usable:
            from kbs.sb import patch
            change=dict(op='set',path=f'scenes/{sid}/beats/{bid}/voice/seed',value=v['seed'],reason='采用新录音候选')
            patch.apply_patch(folder,dict(by='human',reason='重配一句',ops=[change]),retake_scope=scope)
            current=model.read(folder/'storyboard.json')
            state=state_of(folder)
            data=model.read(folder/'takes/measured.json',{})
        if usable:
            measured=data.setdefault(bid,{})
            measured.update(update)
            if stage=='voice' and status=='done':
                measured.pop('voiceQA',None)
            model.write(folder/'takes/measured.json',data)
            compile.publish(folder,current,data)
        mark(folder,state,scope,stage,status,key,msg,v['engine'] if stage=='voice' else 'rule')
        if stage=='voice':
            from kbs import router
            if status=='needs-listen':
                router.voice_review(folder,scope,update)
            elif status=='done':
                router.close_voice_review(folder,scope)
        update_gate(folder, state, scene)
        if forced and failure is not None:
            raise failure


def restore_voice(folder,state,scope,previous,engine):
    bid=scope['beat']
    state['beats'][bid]['voice']=previous
    if engine is None:
        state['engines'].pop(bid,None)
    else:
        state['engines'][bid]=engine
    model.write(folder/'state.json',state)


def mix_scene(folder,sid):
    scope={'scene':sid}
    try:
        mix_stage(folder,sid,scope)
    except control.Cancelled:
        raise
    except Exception as exc:
        msg=diagnostics.record(folder,'mix',scope,exc)
        events.emit(folder,scope,'mix','failed',msg)
        raise


def mix_stage(folder,sid,scope):
    from audio_tools import mix_project
    with model.guard(folder):
        sb=model.read(folder/'storyboard.json')
        sc=model.select(sb['scenes'],sid)
        state=state_of(folder)
        key=graph.inventory(sb,state['engines'])[sid,None]['mix']
        row=cell(state,scope,'mix')
        if any(state['beats'][b['id']]['align']['status']!='done' for b in sc['beats']):
            mark(folder,state,scope,'mix','blocked',key,'等待本场字幕和录音')
            return
        dest=folder/'mix'/sid/(key+'.wav')
        if row['status']=='done' and row.get('key')==key and dest.is_file():
            return
        project=compile.publish(folder)
        ids={b['id'] for b in sc['beats']}
        project['scenes']=[s for s in project['scenes'] if any(l['id'] in ids for l in s['lines'])]
        mark(folder,state,scope,'mix','running',key,'开始场级混音')
    dest.parent.mkdir(parents=True,exist_ok=True)
    try:
        with TemporaryDirectory(dir=dest.parent) as tmp:
            wav=Path(tmp)/'scene.wav'
            mix_project(project,wav)
            os.replace(wav,dest)
        status,msg='done','本场混音完成'
    except Exception as exc:
        status,msg='failed',diagnostics.record(folder,'mix',scope,exc)
    with model.guard(folder):
        state=state_of(folder)
        if (sid,None) in (units:=graph.inventory(model.read(folder/'storyboard.json'),state['engines'])) and units[sid,None]['mix']==key:
            mark(folder,state,scope,'mix',status,key,msg)


def media(folder,scope=None,stages=None,engine=None,run_id=None,force=False,reuse=True):
    scope=scope or {}
    stages=list(graph.STAGES) if stages is None else stages
    if not isinstance(stages,list) or set(stages)-set(graph.STAGES) or engine not in (None,'fake','fish','irodori'):
        raise ValueError('未知阶段或引擎')
    run_id=run_id or uuid.uuid4().hex
    sb=model.read(folder/'storyboard.json')
    if not sb:
        raise ValueError('作品不存在')
    scenes=[model.select(sb['scenes'],scope['scene'])] if scope.get('scene') else sb['scenes']
    selected=scope.get('beats')
    if selected is not None and (not isinstance(selected,list) or set(selected)-{b['id'] for s in scenes for b in s['beats']}):
        raise ValueError('句范围无效')
    if force and not selected:
        raise ValueError('重配需要指定句 ID')
    for sc in scenes:
        beats=[b for b in sc['beats'] if selected is None or b['id'] in selected]
        for b in beats:
            control.checkpoint()
            run_beat(folder,sc['id'],b['id'],engine,stages,force,reuse)
            control.checkpoint()
        if 'mix' in stages and beats:
            mix_scene(folder,sc['id'])
        with model.guard(folder):
            board=model.read(folder/'storyboard.json')
            current=next((s for s in board['scenes'] if s['id']==sc['id']),None)
            if current:
                update_gate(folder,state_of(folder),current)
    result=summary(folder)

    return result


def run(folder,scope=None,stages=None,engine=None,run_id=None,force=False,*,dry_run=False,reuse=True):
    from . import workflow
    if dry_run:
        return workflow.plan(folder,scope or {},stages,engine,force)
    identity=control.register(folder,scope,run_id)
    try:
        with control.executing(folder,identity):
            events.emit(folder,scope or {},'run','running',identity)
            workflow.migrate_stages(folder)
            from kbs import router
            router.migrate_notes(folder)
            if stages is None and not force and model.read(folder/'storyboard.json')['mode']!='manual':
                router.resume_previews(folder)
            result=workflow.execute(folder,scope or {},stages,engine,force,reuse=reuse)
            if stages is None and result['mode']!='manual':
                from .workflow import finish
                result=finish(folder)
            status='failed' if result['failed'] else 'blocked' if result['blocked'] else 'done'
            events.emit(folder,scope or {},'run',status,identity)
            return result
    except control.Cancelled as exc:
        events.emit(folder,scope or {},'run','pending','已取消，仅显式 run 会继续 '+identity)
        return {**summary(folder),'cancelled':True,'cancelMessage':diagnostics.redact(str(exc)) or '已取消'}
    except Exception as exc:
        msg=diagnostics.record(folder,'run',scope or {},exc,run_id=identity)
        events.emit(folder,scope or {},'run','failed',msg)
        raise


def summary(folder):
    with model.guard(folder):
        sb=model.read(folder/'storyboard.json')
        if sb is None:
            raise ValueError('作品不存在')
        state=ai_state.status_view(folder,state_of(folder))
        rows=list(state['beats'].values())
        stages=[stage['status'] for row in rows+list(state['scenes'].values()) for stage in row.values()]
        log=events.since(folder)
        updated=log[-1]['at'] if log else 0
        from kbs import router
        note_ids={row['id'] for row in router.ticket_rows(folder) if router.is_note(row)}
        if note_ids:
            log=[e for e in log if e['stage']!='ticket' or e['scope'].get('ticket') not in note_ids]
        gates={s['id']:events.release(log,s['id'],sb.get('silenceWindow',90),sb.get('mode','semi')) for s in sb['scenes']}
        return dict(id=sb['id'],title=sb['title'],mode=sb.get('mode','semi'),scenes=len(sb['scenes']),beats=len(rows),
                    voiced=sum(row.get('voice',{}).get('status')=='done' for row in rows),preview=sum(row.get('preview',{}).get('status')=='done' for row in rows),
                    stale=stages.count('stale'),outdated=stages.count('outdated'),
                    blocked=sum(s in ('blocked','waiting-claude') for s in stages),
                    failed=stages.count('failed'),release=gates,updatedAt=updated)
