"""Completion state and run decisions for the four creative stages."""
from copy import deepcopy

from kbs.agents import contracts
from kbs.agents.providers import config
from kbs.sb import history,model
from . import events,graph


def context(folder):
    return (model.read(folder/'storyboard.json'), model.read(folder/'brief.json',{}),
            model.read(folder/'outline.json',{}))


def stage_name(stage,scope):
    return stage+'-'+graph.digest(scope['beats']) if 'beats' in scope else stage


def scene_scope(sid,beats=None):
    return {'scene':sid,**({'beats':beats} if beats is not None else {})}


def legacy_mode_keys(stage,current,scope,*,legacy_voice=False):
    board,brief,outline = current
    # The first toggle could also stamp mode as a human edit and lock it.
    sources = board.get('_src', {})
    locks = board.get('_lock', [])
    for mode in ('semi','auto','manual'):
        for source in ({k:v for k,v in sources.items() if k!='mode'},sources):
            for lock in ([k for k in locks if k!='mode'],locks):
                old = {**board,'mode':mode,'_src':source,'_lock':lock}
                yield graph.ai_inputs(stage,old,brief,outline,scope,legacy_mode=True,legacy_voice=legacy_voice)


def previous_keys(stage,current,scope):
    yield graph.ai_inputs(stage,*current,scope,legacy_voice=True)
    if stage != 'outline':
        yield from legacy_mode_keys(stage,current,scope,legacy_voice=True)


def migrate_beat_modes(folder,state,board):
    legacy = {}
    for scene in board['scenes']:
        for beat in scene['beats']:
            row = state['beats'].get(beat['id'],{}).get('direct',{})
            script = graph.stage_key('script',dict(speaker=beat['speaker'],ja=beat['sub']['ja'],zh=beat['sub']['zh']))
            if any(row.get('key')==graph.digest(mode,script) for mode in ('semi','auto','manual')):
                legacy[beat['id']] = (row,script)
    if not legacy:
        return 0
    completed = {}
    batch = []
    for event in events.snapshot(folder):
        stage,status = event['stage'],event['status']
        beat = event['scope'].get('beat')
        if stage=='direct' and beat in legacy:
            batch.append((beat,status))
        elif stage not in ('direct','gate','align','voice','mix','preview','script'):
            mode_patch = stage=='patch' and event['msg']=='切换制作模式'
            for bid,value in batch:
                if not (mode_patch and value=='stale'):
                    completed[bid] = value
            batch.clear()
    completed.update(batch)
    for bid,(row,script) in legacy.items():
        row['key'] = graph.digest(script)
        if row['status']=='stale' and completed.get(bid)=='done':
            row.update(status='done',msg='已确认')
    return len(legacy)


def migrate(folder,state,current):
    """Adopt existing results as the input baseline for the board on disk."""
    scopes = None
    count = 0
    board = current[0]
    snapshots = None
    scene_ids = {s['id'] for s in board['scenes']}
    for sid,stages in state['scenes'].items():
        for name,row in stages.items():
            stage,_,suffix = name.partition('-')
            if stage not in graph.AI_CONTRACTS or sid not in scene_ids|{'production'}:
                continue
            if 'inputKey' in row:
                scope = scene_scope(sid,row.get('beats'))
                key = graph.ai_inputs(stage,*current,scope)
                saved = row['inputKey']
                if saved == key:
                    continue
                matched = saved in previous_keys(stage,current,scope)
                if not matched:
                    # A retake may have replaced the old value entirely. Adopt only a
                    # historical input with the recorded key and the same creative projection.
                    if snapshots is None:
                        snapshots = [model.read(p) for p in reversed(history.snapshots(folder))]
                    for old in snapshots:
                        if not isinstance(old,dict) or 'scenes' not in old:
                            continue
                        if stage != 'outline' and not any(s['id']==sid for s in old['scenes']):
                            continue
                        historical = (old,*current[1:])
                        if graph.ai_inputs(stage,*historical,scope)==key and saved in previous_keys(stage,historical,scope):
                            matched = True
                            break
                if matched:
                    if row.get('key')==saved:
                        row['key'] = key
                    row['inputKey'] = key
                    if row['status']=='stale':
                        row.update(status='done',msg='已完成')
                    count += 1
                continue
            if row['status'] not in ('done','outdated'):
                continue
            selection = None
            if suffix:
                if scopes is None:
                    scopes = {(e['scope'].get('scene'),stage_name(e['stage'],e['scope'])):e['scope']['beats']
                              for e in events.snapshot(folder) if isinstance(e['scope'].get('beats'),list)}
                selection = scopes.get((sid,name))
                if selection is None:
                    continue
                row['beats'] = selection
            scope = scene_scope(sid,selection)
            saved_version,separator,_ = row.get('key','').partition('-')
            contract = graph.AI_CONTRACTS[stage]
            key = graph.ai_inputs(stage,*current,scope)
            version = contracts.version(contract,template_version=saved_version if separator else None)
            row.update(key=key,inputKey=key,version=version,attemptVersion=version)
            count += 1
    return count + migrate_beat_modes(folder,state,board)


def decide(current,state,stage,scope,force=False,*,routes):
    board = current[0]
    rows = state['scenes'].get(scope['scene'],{})
    previous = rows.get(stage_name(stage,scope),{})
    key = graph.ai_inputs(stage,*current,scope)
    version = contracts.version(graph.AI_CONTRACTS[stage],scope,chain=routes[stage])
    if force:
        return 'run','显式强制重跑',key,version,previous
    if stage in ('outline','script') and current[1].get('creativeBrief',{}).get('source_mode')=='owned_draft':
        if previous.get('inputKey')==key and previous['status']=='done':
            return 'keep','沿用已锁定的草稿',key,version,previous
        return 'adopt','沿用已锁定的草稿',key,version,previous
    if previous.get('task') and previous.get('key')==key and previous.get('attemptVersion')==version:
        return 'run','继续等待的人工会话',key,version,previous

    completed = previous.get('inputKey')
    full = rows.get(stage,{})
    if not completed and 'beats' in scope and full.get('inputKey'):
        full_key = graph.ai_inputs(stage,*current,scene_scope(scope['scene']))
        if full['inputKey']==full_key and not previous:
            return ('keep','已完成',key,version,previous) if full['version']==version else (
                'outdated',graph.OUTDATED_MESSAGE,key,version,previous)
    if completed == key:
        if previous['version']!=version:
            return 'outdated',graph.OUTDATED_MESSAGE,key,version,previous
        return 'keep','已完成',key,version,previous
    if stage in ('outline','script') and (completed or full.get('inputKey')) and graph.protects_script(board,scope):
        return 'review','创作输入已变，范围内有人工编辑或锁定，请确认是否重写',key,version,previous
    if stage=='script' and not completed:
        scene = model.select(board['scenes'],scope['scene'])
        beats = [b for b in scene['beats'] if 'beats' not in scope or b['id'] in scope['beats']]
        if beats and not any(b.get('_src',{}).get(path) in ('gemini','claude','openai','session')
                             for b in beats for path in ('sub','sub.ja')):
            return 'adopt','沿用已写入的台本',key,version,previous
    reason = '创作输入已变' if completed or 'beats' in scope and full.get('inputKey') else '尚未完成'
    return 'run',reason,key,version,previous


def status_view(folder,state,current=None):
    current = current or context(folder)
    state = deepcopy(state)
    migrate(folder,state,current)
    routes = config.effective(folder.parent.parent,current[0])
    valid_scenes = {s['id'] for s in current[0]['scenes']}
    for sid,stages in state['scenes'].items():
        for name,row in stages.items():
            stage = name.partition('-')[0]
            if 'inputKey' not in row or (sid not in valid_scenes and stage!='outline'):
                continue
            scope = scene_scope(sid,row.get('beats'))
            action,message,key,_version,_previous = decide(current,state,stage,scope,routes=routes)
            if action in ('review','run') and key!=row['inputKey']:
                row.update(status='stale',msg=message)
            elif action=='outdated':
                row.update(status='outdated',msg=message)
            elif action=='keep' and row['status'] in ('stale','outdated'):
                row.update(status='done',msg=message)
    return state


def statuses(folder,state,current=None):
    return status_view(folder,state,current)['scenes']
