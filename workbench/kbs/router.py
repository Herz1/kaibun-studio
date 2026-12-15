"""追加式工单、快速指令、角色预览与局部重算。"""
from functools import partial
import json
from pathlib import Path
import threading
import time
import uuid

from director_ensemble import strip_directions,apply_directions
from kbs import assets
from kbs.sb import model,patch,importers
from kbs.pipeline import runner,events,workflow,diagnostics,control,ai_state,graph
from kbs.agents import contracts

TABLE=model.read(Path(__file__).with_name('router_phrases.json'))
CLOSED={'applied','rejected'}
NOTE_KINDS={'script','voice','direct','asset','story'}
NOTE_ASSIGNEES={'voice','script','direct'}


def ticket_rows(folder):
    with model.guard(folder):
        path=folder/'tickets.jsonl'
        latest={}
        if path.exists():
            with path.open('rb') as f:
                for line in f:
                    if line.endswith(b'\n'):
                        row=json.loads(line)
                        latest[row['id']]=row
    return list(latest.values())


def legacy_note(row):
    return (row['status']=='waiting-user' and row['by'] in ('claude','gemini') and
            row['intent']=='followup' and row['route']['via']=='note' and
            row['assignee'] in NOTE_KINDS-{'story'} and 'kind' not in row and not row.get('needsHuman'))


def is_note(row):
    return row['status']=='note' or legacy_note(row) or (
        row['status']=='rejected' and row['intent']=='followup' and row['route']['via']=='note' and
        row.get('kind') in NOTE_KINDS-{'story'} and not row.get('needsHuman'))


def tickets(folder,opened=False,*,notes=False):
    rows=(dict(r,status='note',kind=r['assignee']) if legacy_note(r) else r for r in ticket_rows(folder))
    result=[]
    for r in rows:
        if not ((not opened or r['status'] not in CLOSED) and (notes is None or notes==is_note(r))):
            continue
        if (r.get('status')=='preview' and isinstance(r.get('preview'),dict) and
                'changes' not in r['preview'] and isinstance(r.get('patch'),dict)):
            try:
                refreshed=patch.preview_patch(folder,r['patch'])
                r={**r,'preview':{**r['preview'],'changes':refreshed.get('changes',[])}}
            except Exception:
                r={**r,'preview':{**r['preview'],'changes':[]}}
        result.append(r)
    return result


def migrate_notes(folder):
    with model.guard(folder):
        legacy=[r for r in ticket_rows(folder) if legacy_note(r)]
        for row in legacy:
            save(folder,row,'note',kind=row['assignee'])
        return len(legacy)


def save(folder,row,status,**updates):
    with model.guard(folder):
        # 角色降级事件也会更新此工单，写工作结果时保留其完整记录。
        if status!='open' and 'directorRoute' not in updates:
            latest=next((r for r in ticket_rows(folder) if r['id']==row['id']),{})
            if 'directorRoute' in latest:
                row={**row,'directorRoute':latest['directorRoute']}
        row={**row,**updates,'status':status,'at':time.time()}
        with (folder/'tickets.jsonl').open('a+b') as f:
            if f.tell():
                f.seek(-1,2)
                if f.read(1)!=b'\n':
                    f.seek(-len(events.tail(f)),2)
                    f.truncate()
            f.write((json.dumps(row,ensure_ascii=False)+'\n').encode('utf-8'))
        events.emit(folder,{**row['scope'],'ticket':row['id']},'ticket',status,
                    row.get('note') or row['text'],row['by'])
        return row


def scoped_beats(scene,scope):
    if scope.get('beat'):
        return [model.select(scene['beats'],scope['beat'])]
    if scope.get('range'):
        start,end=(model.select(scene['beats'],b) for b in scope['range'])
        a,b=scene['beats'].index(start),scene['beats'].index(end)
        if a>b:
            raise ValueError('句范围倒置')
        return scene['beats'][a:b+1]
    if 'beats' in scope:
        selected=scope['beats']
        if set(selected)-{b['id'] for b in scene['beats']}:
            raise ValueError('句范围无效')
        return [b for b in scene['beats'] if b['id'] in selected]
    return scene['beats']


def entry(text,scope,by):
    if not isinstance(text,str) or not text.strip():
        raise ValueError('工单意见为空')
    return dict(id=uuid.uuid4().hex[:16],text=text,scope=scope,by=by,intent='',assignee=None,
                route={'via':'','matched':[]})


def initial(folder,text,scope,by):
    sb=model.read(folder/'storyboard.json')
    scene=model.select(sb['scenes'],scope['scene'])
    scope=dict(scope)
    span=scope.get('range')
    if span is not None and (not isinstance(span,(list,tuple)) or len(span)!=2):
        raise ValueError('拖选范围需要两个端点')
    if span and all(isinstance(x,(int,float)) for x in span) or 't' in scope and not scope.get('beat'):
        from core import timeline
        project=model.read(folder.parent.parent/'projects'/(sb['id']+'.json'))
        members={b['id'] for b in scene['beats']}
        lines=[e for e in timeline(project)[0] if e['data']['id'] in members]
        if span:
            selected=[e['data']['id'] for e in lines if e['end']>span[0] and e['start']<=span[1]]
            if not selected or span[0]>span[1]:
                raise ValueError('选区没有本场台词')
            scope.update(timeRange=span,range=[selected[0],selected[-1]])
        else:
            current=next((e for e in lines if e['start']<=scope['t']<e['end']),None)
            if current is None:
                raise ValueError('指定时刻没有本场台词')
            scope['beat']=current['data']['id']
    if 'page' in scope and (not scope.get('beat') or type(scope['page'])!=int or scope['page']<1):
        raise ValueError('字幕页需指定所在句和从 1 开始的页码')
    scoped_beats(scene,scope)
    return save(folder,entry(text,scope,by),'open')


def note(folder,scope,text,kind,by,*,needs_human=False,assignee=None):
    if isinstance(scope,str):
        scope={'scene':scope}
    status='waiting-user' if needs_human or kind=='story' else 'note'
    assignee=assignee or ('user' if kind=='story' else kind)
    with model.guard(folder):
        existing=next((t for t in tickets(folder,notes=None) if t['intent']=='followup' and
                       t['text']==text and t['scope']==scope and t.get('kind')==kind and
                       bool(t.get('needsHuman'))==needs_human),None)
        if existing:
            return existing
        return save(folder,entry(text,scope,by),status,kind=kind,needsHuman=needs_human,
                    assignee=assignee,intent='followup',route=dict(via='note',matched=[kind]))


def rewrite_review(folder,stage,scope,key,text):
    with model.guard(folder):
        rows=[t for t in tickets(folder) if t['intent']=='rewrite' and t['scope']==scope and t['stage']==stage]
        for row in rows:
            if row['inputKey']!=key and row['status'] not in CLOSED:
                save(folder,row,'rejected',note='创作输入再次变更')
        existing=next((t for t in rows if t['inputKey']==key),None)
        if existing:
            return existing
        return save(folder,entry(text,scope,'rule'),'waiting-user',intent='rewrite',stage=stage,inputKey=key,
                    assignee='user',candidates=['accept','reject'],route=dict(via='rewrite',matched=[stage]))


def close_rewrite_reviews(folder,stage,scope,note='已重跑创作阶段'):
    for row in tickets(folder,True):
        if row['intent']=='rewrite' and row['stage']==stage and row['scope']==scope:
            save(folder,row,'applied',note=note)


def run_rewrite(folder,row):
    scope={} if row['stage']=='outline' else row['scope']
    if workflow.current_input(folder,row['stage'],row['scope'])!=row['inputKey']:
        raise ValueError('创作输入再次变更，请重新确认')
    run_ticket_stages(folder,scope,[row['stage']],force=True)
    with model.guard(folder):
        latest=model.select(tickets(folder),row['id'])
        if latest['status']=='working':
            save(folder,latest,'waiting-user',note='重写未完成，可重试')


def voice_review(folder,scope,update):
    ticket=next((t for t in tickets(folder,True) if t['intent']=='voice-qa' and t['scope']==scope),None)
    if ticket is None:
        ticket=initial(folder,'这句配音自检没过，请听一下',scope,'fish')
    qa=update['voiceQA']
    return save(folder,ticket,'waiting-user',intent='voice-qa',assignee=None,
                candidates=['accept','revoice','script'],takeKey=qa['takeKey'],
                preview=dict(audio=update['audio'],issues=qa['issues'],rung=qa['rung']),
                note='录音待听：'+', '.join(qa['issues']))


def close_voice_review(folder,scope):
    for ticket in tickets(folder,True):
        if ticket['intent']=='voice-qa' and ticket['scope']==scope:
            save(folder,ticket,'applied',note='新录音已通过自检')


def accept_voice(folder,row):
    scope=row['scope']
    bid=scope['beat']
    state=runner.state_of(folder)
    measured=model.read(folder/'takes/measured.json',{})
    voice=runner.cell(state,scope,'voice')
    if voice['status']!='needs-listen' or measured.get(bid,{}).get('voiceQA',{}).get('takeKey')!=row['takeKey']:
        raise ValueError('配音候选已过期')
    measured[bid].pop('voiceQA')
    model.write(folder/'takes/measured.json',measured)
    board=model.read(folder/'storyboard.json')
    runner.compile.publish(folder,board,measured)
    runner.mark(folder,state,scope,'voice','done',voice['key'],'已人工接受候选','human')
    row=save(folder,row,'applied',note='已人工接受候选')
    runner.update_gate(folder,state,model.select(board['scenes'],scope['scene']))
    return row


def classify(text):
    _,directives=strip_directions(text)
    if directives:
        return 'directions',directives,['rule']
    for key,terms in TABLE['phrases'].items():
        if any(t.casefold() in text.casefold() for t in terms):
            return 'phrase',[key],['rule']
    matches={role:[w for w in terms if w.casefold() in text.casefold()] for role,terms in TABLE['roles'].items()}
    return 'keywords',sum(matches.values(),[]),[r for r,v in matches.items() if v]


def fast(folder,row):
    sb=model.read(folder/'storyboard.json')
    scene=model.select(sb['scenes'],row['scope']['scene'])
    beats=scoped_beats(scene,row['scope'])
    base='scenes/'+scene['id']+'/'
    ops=[]
    def setval(path,value):
        ops.append(dict(op='set',path=base+path,value=value,reason=row['text']))
    route=row['route']
    kind=route['matched'][0] if route['via']=='phrase' else ''
    if kind=='force':
        if not beats:
            raise ValueError('没有可重配的句子')
        return {},True
    if kind=='bgm' or row['assignee']=='music':
        entries=assets.manifest(folder.parent.parent)
        mood=next((m for m,words in TABLE['moods'].items() if any(w in row['text'] for w in words)),scene.get('music',{}).get('mood','daily'))
        if '音效' in row['text']:
            sound=next((s for s in entries if s['kind']=='se' and s['url'] and any(t in row['text'] for t in s['tags'] if len(t)>1)),None)
            if sound:
                for b in beats:
                    setval('beats/'+b['id']+'/sfx',[*b.get('sfx',[]),dict(id=sound['id'],reason=row['text'])])
        else:
            from kbs.rules.resolve import music
            current=music(sb)[scene['id']]
            tracks=[r for r in assets.tracks(entries,mood,sb) if r['url']!=current]
            if tracks:
                setval('music/bgm',tracks[0]['url'])
        if not ops:
            assets.request(folder,scene['id'],'se' if '音效' in row['text'] else 'bgm',row['text'],'曲库无匹配')
    elif route['via']=='directions':
        sounds=model.read(folder.parent.parent/'library/sounds.json',[])
        appended={}
        for name,val in route['matched']:
            val={('特效','白闪'):'闪白',('镜头','推近'):'推进'}.get((name,val),val)
            scoped=any(k in row['scope'] for k in ('beat','range'))
            scene_wide=name in ('时间卡','地点卡','黑底白字','转场') or name in ('特效','BGM') and not scoped
            for b in ([None] if scene_wide else beats):
                target={'speaker':b['speaker']} if b else {}
                apply_directions(target,[(name,val)],sounds,scene=scene_wide)
                target.pop('speaker',None)
                for field,value in target.items():
                    mapping=importers.SCENE_DIRECTIONS if scene_wide else importers.BEAT_DIRECTIONS
                    prefix='beats/'+b['id']+'/' if b else ''
                    if field=='musicDrops':
                        field='soundCues'
                        value=[dict(stop=x['duration']) for x in value]
                    if field in mapping:
                        key=mapping[field].split('.')
                        path=prefix+'/'.join(key)
                        if isinstance(value,list):
                            value=[*appended.get(path,model.get(b or scene,key,[])),*value]
                            appended[path]=value
                        setval(path,value)
    else:
        if kind=='black':
            setval('set/transitionIn',dict(type='fade'))
        for b in beats:
            prefix='beats/'+b['id']+'/'
            if kind in ('speedDown','speedUp'):
                from kbs.rules.resolve import voice
                delta=.05 if kind=='speedUp' else -.05
                setval(prefix+'voice/speed',round(voice(sb,b)['speed']+delta,2))
            elif kind in ('white','shock'):
                fx='whiteout' if kind=='white' else 'crimson_shock'
                setval(prefix+'act/fx',[*b.get('act',{}).get('fx',[]),fx])
            elif kind in ('black','stop'):
                setval(prefix+'sfx',[*b.get('sfx',[]),dict(stop=1.5 if kind=='black' else 1.8)])
            elif kind in ('push','pull'):
                cinema = sb.get('style', {}).get('preset') == 'cinema-pure'
                camera = dict(move=kind) if cinema and kind == 'push' else dict(
                    move=kind,to=1.08 if kind=='push' else 1,dur=.6)
                setval(prefix+'act/camera',camera)
    return dict(by='human',ops=ops,reason=row['text']),False


def background(fn,*args):
    threading.Thread(target=fn,args=args,daemon=threading.current_thread().daemon).start()


def dispatch(row,fn,*args,wait):
    if wait:
        return fn(*args)
    background(fn,*args)
    return row


def fail_ticket(folder,row,exc):
    msg=diagnostics.record(folder,'ticket',{**row['scope'],'ticket':row['id']},exc)
    if isinstance(exc,StageFailure):
        msg=diagnostics.redact(str(exc))
    elif not str(exc) and isinstance(exc,(control.Cancelled,KeyboardInterrupt)):
        msg+=' 已取消'
    with model.guard(folder):
        latest=model.select(tickets(folder,notes=None),row['id'])
        return save(folder,latest,'failed',note=msg)


def finish_ticket(folder,row,fn,*args):
    try:
        fn(*args)
    except (Exception,KeyboardInterrupt,SystemExit) as exc:
        return fail_ticket(folder,row,exc)
    return model.select(tickets(folder,notes=None),row['id'])


class StageFailure(RuntimeError):
    pass


def run_ticket_stages(folder,scope,stages,engine=None,*,force=False):
    result=runner.run(folder,scope,stages,engine,force=force)
    if result.get('cancelled'):
        raise control.Cancelled(result.get('cancelMessage','已取消'))
    # Some stages report failures in state while allowing a production run to continue.
    state=runner.state_of(folder)
    sid=scope.get('scene','production')
    for stage in stages:
        if stage in graph.AI_CONTRACTS or stage=='mix':
            key=ai_state.stage_name(stage,scope) if stage in graph.AI_CONTRACTS else stage
            rows=[state['scenes'].get(sid,{}).get(key,{})]
        else:
            rows=[state['beats'].get(bid,{}).get(stage,{}) for bid in scope.get('beats',[])]
        for row in rows:
            if row.get('status')=='failed' or stage=='voice' and row.get('status')=='blocked':
                raise StageFailure(row['msg'])


def rerun(folder,scope,result,forced):
    stale=result.get('stale',[])
    sb=model.read(folder/'storyboard.json')
    sc=model.select(sb['scenes'],scope['scene'])
    ids=[b['id'] for b in scoped_beats(sc,scope)] if forced else list(dict.fromkeys(
        c['scope']['beat'] for c in stale if c['scope'].get('beat') and c['scope']['scene']==sc['id']))
    stages=['voice','align','preview','mix'] if forced else [s for s in ('voice','align','preview','mix') if any(c['stage']==s for c in stale)]
    if any(c['stage']=='direct' for c in stale):
        # 编剧改词后导演可能改配音参数，媒体阶段仍按各句的缓存键决定是否生产。
        stages=['voicedir','direct','voice','align','preview','mix']
    if stages:
        engines=runner.state_of(folder)['engines']
        groups={}
        for b in ids:
            groups.setdefault(engines.get(b),[]).append(b)
        for engine,selected in groups.items():
            run_ticket_stages(folder,dict(scene=sc['id'],beats=selected),stages,engine,force=forced)
        if not groups and 'mix' in stages:
            run_ticket_stages(folder,dict(scene=sc['id']),['mix'])
    if sb['mode']!='manual':
        workflow.finish(folder)


def apply_accept(folder,row):
    result=patch.apply_patch(folder,row['patch']) if row.get('patch') else {'stale':[]}
    workflow.follow_notes(folder,row['scope'],row.get('directorNotes',{}),(row.get('patch') or {}).get('by','claude'))
    if row['intent']=='voice-qa':
        bid=row['scope']['beat']
        measured=model.read(folder/'takes/measured.json',{}).get(bid,{})
        if measured.get('voiceQA',{}).get('takeKey')==row['takeKey']:
            return voice_review(folder,row['scope'],measured),result if result['stale'] else None
        row=model.select(tickets(folder),row['id'])
    return save(folder,row,'applied',result=result),result


def finish_accept(folder,row,result,forced=False,*,wait):
    if result is None:
        return row
    return dispatch(row,finish_ticket,folder,row,rerun,folder,row['scope'],result,forced,wait=wait)


def timer(folder,identity):
    while True:
        with model.guard(folder):
            row=model.select(tickets(folder),identity)
            if row['status']!='preview':
                return
            deadline=row.get('deadline')
            if deadline is None:
                played=[e['at'] for e in events.since(folder) if e['scope'].get('scene')==row['scope']['scene'] and e['stage']=='playback' and e['status']=='ended' and e['at']>=row['at']]
                deadline=min(played)+90 if played else None
            if deadline is not None and time.time()>=deadline:
                row,result=apply_accept(folder,row)
                break
        time.sleep(.25)
    finish_accept(folder,row,result,wait=False)


def resume_previews(folder):
    # 服务启动及查询不会执行工作，显式续跑恢复仍在等待接受的预览。
    for row in tickets(folder,True):
        if row['status']=='preview':
            background(timer,folder,row['id'])


def work(folder,identity,*,wait=False):
    with model.mutex(folder/('ticket-'+model.safe_id(identity)+'.lock')):
        with model.guard(folder):
            row=model.select(tickets(folder),identity)
            if row['status'] not in ('routing','waiting-claude'):
                return row
            row=save(folder,row,'working')
        try:
            if row['assignee']=='revoice' and row['intent']=='voice-qa':
                final=finish_ticket(folder,row,rerun,folder,row['scope'],{},True)
                if final['status']=='working':
                    return fail_ticket(folder,row,RuntimeError('分镜输入已变，重配结果未采用'))
                return final
            if row['assignee'] in ('rule','music'):
                with model.guard(folder):
                    change,forced=fast(folder,row)
                    row,result=apply_accept(folder,{**row,'patch':change})
                return finish_accept(folder,row,result,forced,wait=wait)
            sb=model.read(folder/'storyboard.json')
            if sb['mode']=='manual':
                return save(folder,row,'waiting-user',note='手动模式，请人工处理')
            change,notes=workflow.proposal(folder,row['assignee'],row['scope']['scene'],row,resume=row.get('taskId'))
            with model.guard(folder):
                if row['intent']=='voice-qa':
                    latest=model.select(tickets(folder),identity)
                    if latest['status'] in CLOSED or latest['takeKey']!=row['takeKey']:
                        return latest
                preview=patch.preview_patch(folder,change)
                preview.setdefault('changes',[])
                if row['intent']=='voice-qa':
                    preview={**row['preview'],**preview}
                window=sb.get('silenceWindow',90)
                row=save(folder,row,'preview',patch=change,preview=preview,directorNotes=notes,
                         deadline=None if window=='after-scene' else time.time()+window)
                if sb['mode']=='auto':
                    row,result=apply_accept(folder,row)
            if sb['mode']=='auto':
                return finish_accept(folder,row,result,wait=wait)
            # Foreground callers return the saved preview for review.
            if not wait:
                background(timer,folder,identity)
            return row
        except contracts.Waiting as exc:
            return save(folder,row,'waiting-claude',note=str(exc),taskId=exc.task)
        except (Exception,KeyboardInterrupt,SystemExit) as exc:
            return fail_ticket(folder,row,exc)


def submit(folder,text,scope,*,wait=False):
    via,matched,roles=classify(text)
    row=initial(folder,text,scope,'human')
    row=save(folder,row,'routing',intent=via,route=dict(via=via,matched=matched))
    if len(roles)!=1:
        return save(folder,row,'waiting-user',candidates=(roles or ['voice','script','direct'])[:3])
    row=save(folder,row,'routing',assignee=roles[0])
    if wait or roles[0] in ('rule','music'):
        return work(folder,row['id'],wait=wait)
    return dispatch(row,work,folder,row['id'],wait=wait)


def resolve(folder,identity,action,assignee=None,text=None,*,wait=False):
    with model.guard(folder):
        migrate_notes(folder)
        row=model.select(tickets(folder,notes=None),identity)
        if row['status'] in CLOSED:
            return row
        task=partial(work,wait=True) if wait else work
        args=(folder,identity)
        if row['status']=='note':
            if action in ('dismiss','reject'):
                return save(folder,row,'rejected')
            if action!='promote' or assignee not in NOTE_ASSIGNEES:
                raise ValueError('备注可以关闭，或交给编剧、语音导演、分镜导演')
            row=save(folder,row,'routing',assignee=assignee,route=dict(via='user',matched=[assignee]))
        elif row['intent']=='rewrite':
            if row['status'] not in ('waiting-user','failed') or action not in ('accept','reject'):
                raise ValueError('请确认重写或保留当前创作结果')
            if action=='reject':
                return save(folder,row,'rejected',note='保留当前创作结果')
            if workflow.current_input(folder,row['stage'],row['scope'])!=row['inputKey']:
                raise ValueError('创作输入再次变更，请重新确认')
            row=save(folder,row,'working')
            task,args=finish_ticket,(folder,row,run_rewrite,folder,row)
        elif row['intent']=='voice-qa' and action=='reject':
            if row['status']=='preview':
                measured=model.read(folder/'takes/measured.json',{}).get(row['scope']['beat'],{})
                if measured.get('voiceQA',{}).get('takeKey')==row['takeKey']:
                    return voice_review(folder,row['scope'],measured)
            raise ValueError('请接受候选、重配或交给写手')
        elif (row['intent']=='voice-qa' and row['status'] in ('waiting-user','failed') and
              (action=='accept' or action=='route' and assignee=='accept')):
            row=accept_voice(folder,row)
            task,args=finish_ticket,(folder,row,workflow.finish,folder)
        elif action=='accept' and row['status']=='preview':
            row,result=apply_accept(folder,row)
            if result is None:
                return row
            task,args=finish_ticket,(folder,row,rerun,folder,row['scope'],result,False)
        elif action=='reject' and row['status']!='working':
            row=save(folder,row,'rejected')
            task,args=finish_ticket,(folder,row,workflow.finish,folder)
        else:
            if action=='reply' and text and row['status'] not in ('working','routing'):
                row=save(folder,row,'waiting-user',text=row['text']+'\n'+text,note=text)
                assignee=assignee or row.get('assignee')
                if assignee not in TABLE['roles']:
                    return row
                action='route'
            allowed=assignee in TABLE['roles'] or row['intent']=='voice-qa' and assignee=='revoice'
            if action!='route' or row['status'] not in ('waiting-user','failed') or not allowed:
                raise ValueError('当前工单状态不支持此操作')
            row=save(folder,row,'routing',assignee=assignee,route=dict(via='user',matched=[assignee]))
    return dispatch(row,task,*args,wait=wait)
