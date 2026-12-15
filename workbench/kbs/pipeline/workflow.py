"""作品与逐场创作。下一场撰写与当前场媒体生产最多相隔一场。"""
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
import time
import uuid
from kbs import assets,creative
from kbs.agents import contracts,prompts
from kbs.agents.providers import config,runtime
from kbs.lore import storyboard as lore
from kbs.sb import model,patch,compile,importers
from . import ai_state,runner,control,diagnostics,events,graph


def create(root,args):
    folder=model.directory(args.get('id') or 'story-'+uuid.uuid4().hex[:10],root)
    if (args.get('length','short') not in ('short','medium','long') or not isinstance(args.get('cast',[]),list)
            or args.get('idea') is not None and not isinstance(args['idea'],str)):
        raise ValueError('灵感、篇幅或角色列表无效')
    creative_brief,imported,cast=creative.prepare(folder.name,args)
    sb,measured=imported[:2] if imported else (model.new(folder.name),{})
    sb['title']=creative_brief['title']
    sb.update({k:args[k] for k in ('mode','voiceEngine','silenceWindow','budget') if k in args})
    revision_of=args.get('revisionOf') or args.get('revision_of')
    if revision_of and not sb.get('revisionOf'):
        sb['revisionOf']=model.safe_id(revision_of)
    if args.get('voiceReuse') is not None:
        sb['voiceReuse']=bool(args['voiceReuse'])
    elif args.get('no_reuse'):
        sb['voiceReuse']=False
    if args.get('agents') is not None:
        sb['agents']=args['agents']
    brief={k:args.get(k,default) for k,default in [('tone',''),('style',''),('length','short')]}
    brief.update(idea=creative_brief['story_seed'],cast=cast,creativeBrief=creative_brief)
    brief.update({k:sb[k] for k in ('mode','silenceWindow','voiceEngine')})
    for who in cast:
        sb['cast'].setdefault(model.safe_id(who),{})
    model.validate(sb)
    config.effective(root,sb)
    with model.guard(folder):
        if (folder/'storyboard.json').exists() or (root/'projects'/(folder.name+'.json')).exists():
            raise ValueError('作品 ID 已存在')
        model.write(folder/'brief.json',brief)
        runner.initialize(folder,sb,measured)
        events.emit(folder,{},'intake','done','立项完成','human')
    return folder


def clone(root,source_id,target_id,*,revision_of=None,voice_reuse=None):
    source_folder=model.directory(source_id,root)
    source_sb=model.read(source_folder/'storyboard.json')
    if not isinstance(source_sb,dict):
        raise ValueError('找不到来源分镜作品 '+str(source_id))
    folder=model.directory(target_id,root)
    sb=importers.clone_storyboard(source_sb,folder.name,revision_of=revision_of or source_sb['id'],voice_reuse=voice_reuse)
    with model.guard(folder):
        if (folder/'storyboard.json').exists() or (root/'projects'/(folder.name+'.json')).exists():
            raise ValueError('作品 ID 已存在')
        source_brief=model.read(source_folder/'brief.json')
        if source_brief is not None:
            model.write(folder/'brief.json',source_brief)
        runner.initialize(folder,sb,{})
        events.emit(folder,{},'intake','done','克隆自 '+source_sb['id'],'human')
    return folder


def set_agents(folder,selection):
    if selection is not None:
        config.routes(selection)
    with model.guard(folder):
        config.effective(folder.parent.parent,{'agents':selection})
        current=model.read(folder/'storyboard.json').get('agents')
        if current!=selection:
            op=dict(op='unset',path='agents') if selection is None else dict(op='set',path='agents',value=selection)
            result=patch.apply_patch(folder,dict(by='human',reason='切换创作供应商',ops=[op]))
            if result['rejected']:
                raise ValueError(result['rejected'][0]['reason'])


def record(folder,stage,scope,status,key,version,msg,task=None,agent=None):
    with model.guard(folder):
        state=runner.state_of(folder)
        current=runner.cell(state,scope,ai_state.stage_name(stage,scope))
        fields={k:current[k] for k in ('inputKey','version') if k in current}
        if status=='done':
            fields.update(inputKey=key,version=version)
        if 'beats' in scope:
            fields['beats']=scope['beats']
        runner.mark(folder,state,scope,stage,status,key,msg,agent or 'rule',
                    task=task,attemptVersion=version,**fields)


def migrate_stages(folder):
    with model.guard(folder):
        state=runner.state_of(folder)
        count=ai_state.migrate(folder,state,ai_state.context(folder))
        if count:
            model.write(folder/'state.json',state)
        return count


def begin_stage(folder,stage,scope,force):
    from kbs import router
    with model.guard(folder):
        current=ai_state.context(folder)
        routes=config.effective(folder.parent.parent,current[0])
        action,msg,key,version,previous=ai_state.decide(current,runner.state_of(folder),stage,scope,force,routes=routes)
        if action!='run':
            if action=='review':
                record(folder,stage,scope,'stale',key,version,msg)
                router.rewrite_review(folder,stage,scope,key,msg)
            elif action=='adopt' or action=='keep' and previous.get('status') in ('stale','outdated'):
                record(folder,stage,scope,'done',key,version,msg)
            elif action=='outdated' and previous.get('inputKey'):
                record(folder,stage,scope,'outdated',key,version,msg)
            if action in ('keep','outdated') and stage in ('script','outline') and previous.get('status')=='stale':
                router.close_rewrite_reviews(folder,stage,scope,'创作输入已恢复')
            return None
        resume=previous.get('task') if not force and previous.get('key')==key and previous.get('attemptVersion')==version else None
        record(folder,stage,scope,'running',key,version,msg,agent=routes[stage][0])
        return key,version,resume,routes[stage]


def current_input(folder,stage,scope):
    current=ai_state.context(folder)
    if scope['scene']!='production' and not any(s['id']==scope['scene'] for s in current[0]['scenes']):
        return None
    return graph.ai_inputs(stage,*current,scope)


def actor_for(stage,answer):
    default='claude' if stage=='direct' else 'gemini'
    return runtime.ACTORS.get(getattr(answer,'provider',None),default)


def outline(folder,force=False):
    from kbs import router
    stage='outline'
    scope={'scene':'production'}
    start=begin_stage(folder,stage,scope,force)
    if start is None:
        return True
    key,version,resume,chain=start
    try:
        prompt=prompts.render(folder,stage)
        value=contracts.ask(folder,stage,prompt,scope,force=force,resume=resume,input_key=key,chain=chain)
        actor=actor_for(stage,value)
        with model.guard(folder):
            control.checkpoint()
            if current_input(folder,stage,scope)!=key:
                record(folder,stage,scope,'stale',key,version,'输入已变，本次结果仅作缓存')
                return False
            sb=model.read(folder/'storyboard.json')
            if not sb['scenes']:
                entries=assets.manifest(folder.parent.parent)
                ops=[dict(op='set',path='title',value=value['title'])]
                for i,s in enumerate(value['scenes'],1):
                    sid=f's{i:02}'
                    background=assets.background(entries,s['backgroundHint'],folder.parent.parent)
                    setting=dict(card=dict(title=s['time'],subtitle=s['place'],style='cinema'))
                    if background:
                        setting['background']=background
                    else:
                        assets.request(folder,sid,'background',s['backgroundHint'],s['purpose'])
                    scene=dict(id=sid,title=s['title'],set=setting,cast=s['cast'],notes=s['purpose'],music=dict(mood=s['mood']))
                    ops.append(dict(op='insert_scene',value=scene,reason=s['purpose']))
                result=patch.apply_patch(folder,dict(by=actor,reason='建立分场大纲',ops=ops))
                if result['rejected']:
                    raise ValueError('；'.join(op['reason'] for op in result['rejected']))
            # 更新创作参考，已建立的场景和句 ID 继续供录音、工单引用。
            model.write(folder/'outline.json',value)
            record(folder,stage,scope,'done',current_input(folder,stage,scope),version,'分场大纲已就绪',agent=actor)
            router.close_rewrite_reviews(folder,stage,scope)
    except control.Cancelled:
        record(folder,stage,scope,'pending',key,version,'已取消')
        raise
    except contracts.Waiting as exc:
        record(folder,stage,scope,'waiting-claude',key,version,str(exc),exc.task,agent='session')
        return False
    except Exception as exc:
        record(folder,stage,scope,'failed',key,version,diagnostics.record(folder,stage,scope,exc))
        return False
    return True


def script_errors(rows):
    from lint_script import check_ja
    from voice_routing import resolve_speaker
    issues=[]
    for i,b in enumerate(rows,1):
        check_ja(b['speaker'],b['ja'],str(i),issues)
        if not b['ja'].strip() or not b['zh'].strip() or not resolve_speaker(b['speaker']):
            issues.append(dict(severity='error',message=f'第 {i} 句缺少台词、字幕或角色无效'))
    return [x for x in issues if x['severity']=='error']


class LintBlocked(ValueError):
    pass


def proposal(folder,stage,sid,ticket=None,beat_ids=None,*,force=False,resume=None,input_key=None,chain=None):
    from kbs.router import scoped_beats
    scope={'scene':sid,**({'ticket':ticket['id']} if ticket else {})}
    sb=model.read(folder/'storyboard.json')
    scene=model.select(sb['scenes'],sid)
    beats=scoped_beats(scene,ticket['scope']) if ticket else scene['beats']
    if beat_ids is not None:
        beats=[b for b in beats if b['id'] in beat_ids]
        scope['beats']=[b['id'] for b in beats]
    errors=[]
    for attempt in range(3):
        prompt=prompts.render(folder,stage,sid,ticket,errors,beat_ids)
        answer=contracts.ask(folder,stage,prompt,scope,force=force,resume=resume,input_key=input_key,chain=chain)
        resume=None
        actor=actor_for(stage,answer)
        if stage!='script':
            break
        errors=script_errors(answer['beats'])
        if (ticket or beat_ids is not None) and len(answer['beats'])!=len(beats):
            errors.append(dict(message='仅改指定范围，须按原顺序返回相同句数'))
        if not errors:
            break
        errors=[{**error,'attempt':attempt+1} for error in errors]
        events.emit(folder,scope,'script','lint','；'.join(x['message'] for x in errors),actor)
    else:
        raise LintBlocked('；'.join(x['message'] for x in errors))
    ops=[]
    base='scenes/'+sid+'/'
    ids={b['id']:b for b in beats}
    notes={}
    filtered=[]
    if stage=='script':
        brief=model.read(folder/'brief.json',{})
        notes=[]
        if answer['notes'].strip():
            notes.append(dict(kind='script',text=answer['notes']))

        def accept_lore(issues,changes,scope):
            errors=[]
            for severity,message in issues:
                if severity=='error':
                    errors.append(message)
                else:
                    notes.append(dict(kind='script',scope=scope,text=message))
            if errors:
                for op in changes:
                    filtered.append(dict(op=op['op'],path=op.get('path',base+'beats'),
                                         reason='；'.join(dict.fromkeys(errors))))
            return not errors

        if 'lore' in answer and not ticket and beat_ids is None and answer['lore']!=scene.get('lore'):
            change=dict(op='set',path=base+'lore',value=answer['lore'])
            updated={**scene,'lore':answer['lore']}
            scene_issues=list(lore.issues(updated,brief))
            for previous in scene['beats']:
                earlier=set(lore.issues(scene,brief,previous))
                scene_issues.extend(issue for issue in lore.issues(updated,brief,previous)
                                    if issue not in earlier)
            if accept_lore(scene_issues,[change],{'scene':sid}):
                if not model.locked(model.owner(sb,change['path'])):
                    scene=updated
                ops.append(change)
        for i,row in enumerate(answer['beats']):
            value=dict(speaker=row['speaker'],sub={'ja':row['ja'],'zh':row['zh']},
                       voice={'monologue':row['monologue']},notes=row['intent'])
            if 'lore' in row:
                value['lore']=row['lore']
            if i<len(beats):
                b=beats[i]
                line_path=base+'beats/'+b['id']+'/'
                changes=[]
                projected={**b,'sub':dict(b['sub']),'voice':dict(b.get('voice',{}))}
                if row['ja']!=b['sub']['ja'] and 'tags' in b.get('voice',{}) and not model.locked(model.owner(sb,line_path+'sub/ja')):
                    changes.append(dict(op='unset',path=line_path+'voice/tags',reason='日文已变，重新导演'))
                fields=[('speaker',value['speaker']),('sub/ja',row['ja']),('sub/zh',row['zh']),
                        ('voice/monologue',row['monologue']),('notes',row['intent'])]
                if 'lore' in value:
                    fields.append(('lore',value['lore']))
                for field,val in fields:
                    if model.get(b,field.split('/'))!=val:
                        path=line_path+field
                        changes.append(dict(op='set',path=path,value=val,reason=row['intent']))
                        if not model.locked(model.owner(sb,path)):
                            model.assign(projected,field.split('/'),val)
                if accept_lore(lore.issues(scene,brief,projected),changes,{'scene':sid,'beat':b['id']}):
                    ops.extend(changes)
            else:
                change=dict(op='insert_beat',scene=sid,value=value,reason=row['intent'])
                if accept_lore(lore.issues(scene,brief,value),[change],{'scene':sid}):
                    ops.append(change)
        for b in beats[len(answer['beats']):]:
            ops.append(dict(op='delete_beat',scene=sid,beat=b['id'],reason='新版台本缩短'))
    elif stage=='voice':
        for row in answer['beats']:
            bid=row['id']
            if bid not in ids:
                filtered.append(dict(op='set',path=base+'beats/'+bid+'/voice',reason='越权路径'))
                continue
            for field,val in row['voice'].items():
                ops.append(dict(op='set',path=base+'beats/'+bid+'/voice/'+field,value=val,reason=row['reason']))
    else:
        notes=answer['notes']
        op_contract=contracts.schema('direct')['properties']['ops']['items']
        for op in answer['ops']:
            try:
                contracts.validate_direct_op(op,op_contract)
            except ValueError as exc:
                fields=op if isinstance(op,dict) else {}
                path=fields.get('path')
                filtered.append(dict(op=fields.get('op'),path=path if isinstance(path,str) else '',reason=str(exc)))
                continue
            bits=op['path'].split('/')
            ok=(bits[:2]==['scenes',sid] and len(bits)>=3 and (
                bits[2] in ('set','music') and beat_ids is None and not (ticket and any(k in ticket['scope'] for k in ('beat','beats','range','page','t'))) or
                len(bits)>=5 and bits[2]=='beats' and bits[3] in ids and
                (bits[4] in ('act','face','timing','style','sfx') or bits[4:6] in (['sub','fx'],['sub','emphasis']))))
            if ok:
                ops.append(op)
            else:
                filtered.append(dict(op=op['op'],path=op['path'],reason='越权路径'))
    return dict(by=actor,reason=answer.get('summary') or (ticket or {}).get('text') or stage,
                ops=ops,filtered=filtered),notes


def follow_notes(folder,scope,notes,by='claude'):
    from kbs import router
    if isinstance(notes,dict):
        for want in notes.get('assetRequests',[]):
            req=want if isinstance(want,dict) else dict(kind='image',want=want,why='分镜导演请求')
            assets.request(folder,scope['scene'],**{k:req[k] for k in ('kind','want','why')})
            router.note(folder,scope,req['want']+' · '+req['why'],'asset',by,needs_human=req.get('needsHuman',False))
        notes=[dict(kind=role,text=message) if isinstance(message,str) else {'kind':role,**message}
               for key,role in [('forWriter','script'),('forVoice','voice')] for message in notes.get(key,[])]
    for note in notes:
        if note['text'].strip():
            router.note(folder,note.get('scope',scope),note['text'],note['kind'],by,needs_human=note.get('needsHuman',False))


def author(folder,sid,stages,beat_ids=None,force=False):
    from kbs import router
    for stage in ('script','voicedir','direct'):
        if stage not in stages:
            continue
        control.checkpoint()
        sb=model.read(folder/'storyboard.json')
        scene=model.select(sb['scenes'],sid)
        beats=[b for b in scene['beats'] if beat_ids is None or b['id'] in beat_ids]
        selection=None if beat_ids is None else [b['id'] for b in beats]
        scope=ai_state.scene_scope(sid,selection)
        start=begin_stage(folder,stage,scope,force)
        if start is None:
            continue
        key,version,resume,chain=start
        def progress(status,message,task=None):
            record(folder,stage,scope,status,key,version,message,task)
        try:
            change,notes=proposal(folder,graph.AI_CONTRACTS[stage],sid,beat_ids=selection,force=force,
                                  resume=resume,input_key=key,chain=chain)
            control.checkpoint()
            with model.guard(folder):
                if current_input(folder,stage,scope)!=key:
                    progress('stale','输入已变，本次结果仅作缓存')
                    return False
                if change['ops'] or change.get('filtered'):
                    result=patch.apply_patch(folder,change)
                    for rejected in result['rejected']:
                        events.emit(folder,{'scene':sid},stage,'rejected',rejected['path']+' '+rejected['reason'])
                actor=change.get('by',actor_for(stage,{}))
                follow_notes(folder,scope,notes,actor)
                if stage=='script' and change.get('filtered') and not model.select(
                        model.read(folder/'storyboard.json')['scenes'],sid)['beats']:
                    progress('blocked','考据校验后没有可采用的台词')
                    return False
                if resume:
                    for ticket in router.tickets(folder,True):
                        if ticket.get('taskId')==resume and ticket['route']['via']=='claude-queue':
                            router.save(folder,ticket,'applied',note='会话答复已处理')
                record(folder,stage,scope,'done',current_input(folder,stage,scope),version,'创作工作完成',agent=actor)
                if stage=='script':
                    router.close_rewrite_reviews(folder,stage,scope)
        except control.Cancelled:
            progress('pending','已取消')
            raise
        except contracts.Waiting as exc:
            progress('waiting-claude',str(exc),exc.task)
            return False
        except LintBlocked as exc:
            msg=diagnostics.record(folder,stage,scope,exc)
            router.note(folder,scope,diagnostics.redact(str(exc)),'script','gemini',needs_human=True,assignee='user')
            progress('blocked',msg)
            return False
        except Exception as exc:
            progress('failed',diagnostics.record(folder,stage,scope,exc))
            return False
    return True


def run_options(sb,scope,stages,engine,force):
    if force and stages is None:
        stages=['voice','align','preview','mix']
    if (stages is not None and (not isinstance(stages,list) or set(stages)-set(graph.STAGES)-set(graph.AI_CONTRACTS))
            or engine not in (None,'fake','fish','irodori')):
        raise ValueError('未知阶段或引擎')
    media_stages=list(graph.STAGES) if stages is None else [s for s in stages if s in graph.STAGES]
    ai_stages=set(graph.AI_CONTRACTS) if stages is None else set(stages)&graph.AI_CONTRACTS.keys()
    force_voice=force and 'voice' in media_stages
    if force_voice and not scope.get('beats'):
        raise ValueError('重配需要指定句 ID')
    if sb['mode']!='manual' and force:
        if ai_stages-{'outline'} and not scope.get('scene'):
            raise ValueError('强制重跑创作阶段需要指定场景')
        if 'outline' in ai_stages and (scope.get('scene') or scope.get('beats')):
            raise ValueError('大纲重跑使用全片范围')
    if scope.get('scene') or scope.get('beats'):
        ai_stages.discard('outline')
    if sb['mode']=='manual':
        ai_stages.clear()
    return ai_stages,media_stages,force_voice


def scoped_scenes(sb,scope):
    scenes=[model.select(sb['scenes'],scope['scene'])] if scope.get('scene') else sb['scenes']
    selected=scope.get('beats')
    if selected is not None:
        if not isinstance(selected,list) or set(selected)-{b['id'] for s in scenes for b in s['beats']}:
            raise ValueError('句范围无效')
        scenes=[s for s in scenes if any(b['id'] in selected for b in s['beats'])]
    return scenes,selected


def plan(folder,scope,stages,engine,force):
    current=ai_state.context(folder)
    sb=current[0]
    state=runner.state_of(folder)
    migrated=ai_state.migrate(folder,state,current)
    routes=config.effective(folder.parent.parent,sb)
    ai_stages,media_stages,force_voice=run_options(sb,scope,stages,engine,force)
    if sb['mode']!='manual':
        # Beat-level confirmations are bookkeeping for the creative stages above.
        media_stages=[s for s in media_stages if s not in ('script','direct')]
    scenes,selected=scoped_scenes(sb,scope)
    plan,deferred=[],[]
    def creative(stage,local):
        action,reason,*_=ai_state.decide(current,state,stage,local,force,routes=routes)
        if action=='run':
            plan.append(dict(stage=stage,scope=local,reason=reason))
        elif action in ('outdated','review'):
            deferred.append(dict(stage=stage,scope=local,status='stale' if action=='review' else action,reason=reason))
    if 'outline' in ai_stages and (folder/'brief.json').exists():
        creative('outline',{'scene':'production'})
    measured=model.read(folder/'takes/measured.json',{})
    units=graph.inventory(sb,state['engines'])
    for scene in scenes:
        sid=scene['id']
        beats=[b for b in scene['beats'] if selected is None or b['id'] in selected]
        local=ai_state.scene_scope(sid,None if selected is None else [b['id'] for b in beats])
        for stage in ('script','voicedir','direct'):
            if stage in ai_stages:
                creative(stage,local)
        plan.extend(runner.plan_media(folder,sb,scene,beats,state,measured,units,media_stages,engine,force_voice))
    return dict(id=sb['id'],dryRun=True,migratedStages=migrated,plan=plan,deferred=deferred)


def execute(folder,scope,stages,engine,force,reuse=True):
    sb=model.read(folder/'storyboard.json')
    ai_stages,media_stages,force_voice=run_options(sb,scope,stages,engine,force)
    if sb['mode']=='manual':
        return runner.media(folder,scope,media_stages,engine,force=force_voice,reuse=reuse)
    if 'outline' in ai_stages and (folder/'brief.json').exists() and not outline(folder,force):
        return runner.summary(folder)
    scenes,selected=scoped_scenes(model.read(folder/'storyboard.json'),scope)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future=None
        for i,scene in enumerate(scenes):
            sid=scene['id']
            ready=future.result() if future else author(folder,sid,ai_stages,selected,force)
            if i+1<len(scenes):
                future=pool.submit(copy_context().run,author,folder,scenes[i+1]['id'],ai_stages,selected,force)
            if ready and media_stages:
                local={**scope,'scene':sid}
                if selected is not None:
                    local['beats']=[b['id'] for b in scene['beats'] if b['id'] in selected]
                runner.media(folder,local,media_stages,engine,force=force_voice,reuse=reuse)
    return runner.summary(folder)


def finish(folder):
    """等待可计时的场；未结工单交回后由该次显式操作继续推进。"""
    from kbs.agents import render
    while True:
        control.checkpoint()
        state=runner.summary(folder)
        if state['mode']=='manual' or not state['scenes'] or state['failed'] or state['blocked']:
            return state
        rows=runner.state_of(folder)['scenes']
        if any(rows.get(s,{}).get('mix',{}).get('status')!='done' for s in state['release']):
            return state
        gates=list(state['release'].values())
        if all(g['status']=='released' for g in gates):
            render.export(folder)
            return runner.summary(folder)
        if any(g['status']!='countdown' and g['status']!='released' for g in gates):
            return state
        time.sleep(min(.25,max(.01,min(g['remaining'] for g in gates if g['status']=='countdown'))))
