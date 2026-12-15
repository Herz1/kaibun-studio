"""v11 的本机 JSON、后台任务和 SSE 接口。"""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import json
import threading
import time
import uuid

import core
from core import ROOT
from .sb import model,patch,markup,importers,history
from .pipeline import ai_state,runner,events,graph,control,workflow
from . import assets,router
from .agents.providers import config as agent_config, runtime as agent_runtime


# 站位横坐标映射：与 v11 编译时的初始站位一致（director_ensemble.POSITIONS），
# 这样只调整顺序时人物不会整体平移。（旧版 core.compile_script 用 .34/.66 等，不适用于 v11。）
from director_ensemble import POSITIONS as PLACEMENT_SLOTS


def load_folder(identity,root=ROOT):
    folder=model.directory(identity,root)
    if not (folder/'storyboard.json').is_file():
        raise ValueError('找不到分镜作品 '+identity)
    return folder


def import_production(identity,kind,path=None,text=None,root=ROOT,*,revision_of=None,voice_reuse=None):
    root=Path(root)
    folder=model.directory(identity,root)
    if kind not in ('project','bilingual','markup') or (path is None)==(text is None):
        raise ValueError('须提供一种导入格式以及 text 或 path')
    if path is not None:
        path=Path(path)
        if kind=='project' and len(path.parts)==1 and not path.suffix:
            path=root/'projects'/(model.safe_id(path.name)+'.json')
        raw=path.read_bytes()
    else:
        raw=text.encode()
    fingerprint=hashlib.sha256(kind.encode()+b'\0'+raw).hexdigest()
    with model.guard(folder):
        existing=model.read(folder/'storyboard.json')
        if existing:
            if model.read(folder/'source.json')!={'sha256':fingerprint}:
                raise ValueError('此作品已有分镜，请以补丁修改或使用新 ID')
            sb=existing
        else:
            if (root/'projects'/(identity+'.json')).exists():
                raise ValueError('同名工程已存在')
            if kind=='markup':
                sb=markup.parse(raw.decode('utf-8-sig'),identity)
                measured={}
            elif kind=='project':
                sb,measured=importers.convert(json.loads(raw))
            else:
                with TemporaryDirectory() as temp:
                    source=Path(temp)/'bilingual.md'
                    source.write_bytes(raw)
                    sb,measured=importers.from_bilingual(source)
            sb['id']=identity
            if revision_of and not sb.get('revisionOf'):
                sb['revisionOf']=model.safe_id(revision_of)
            if voice_reuse is not None:
                sb['voiceReuse']=bool(voice_reuse)
            model.validate(sb)
            runner.initialize(folder,sb,measured)
            model.write(folder/'source.json',{'sha256':fingerprint})
    warnings=[b['id']+' 原 Fish 请求不符合当前标签规则，保留在 legacy'
              for s in sb['scenes'] for b in s['beats'] if 'fishText' in b.get('legacy',{})]
    return dict(id=identity,scenes=len(sb['scenes']),beats=sum(len(s['beats']) for s in sb['scenes']),warnings=warnings)


def clone_production(source_id,target_id,*,voice_reuse=None,root=ROOT):
    root=Path(root)
    folder=workflow.clone(root,source_id,target_id,voice_reuse=voice_reuse)
    sb=model.read(folder/'storyboard.json')
    return dict(id=sb['id'],revisionOf=sb.get('revisionOf'),voiceReuse=sb.get('voiceReuse',True),
                scenes=len(sb['scenes']),beats=sum(len(s['beats']) for s in sb['scenes']))


def launch(folder,args):
    scope=args.get('scope')
    stages=args.get('stages')
    if args.get('dryRun'):
        return runner.run(folder,scope,stages,args.get('engine'),force=args.get('force',False),dry_run=True)
    if args.get('force') and (stages is None or 'voice' in stages) and not (scope or {}).get('beats'):
        raise ValueError('重配需要指定句 ID')
    identity=control.register(folder,scope)
    reuse=args.get('reuse',True)
    def work():
        try:
            runner.run(folder,scope,args.get('stages'),args.get('engine'),identity,args.get('force',False),reuse=reuse)
        except Exception:
            # runner records the error and event before returning from this thread.
            pass
    threading.Thread(target=work,daemon=True).start()
    return {'runId':identity}


def availability(folder=None,root=ROOT):
    import core
    from gws import _memory
    providers=agent_runtime.table(folder)
    board=model.read(folder/'storyboard.json') if folder else None
    routes=agent_config.effective(folder.parent.parent if folder else root,board)
    return dict(providers=providers,agents={role:chain[0] for role,chain in routes.items()},routes=routes,
                claude={'found':providers['claude-cli']['available'],'remaining':providers['claude-cli']['remaining']},
                agy=providers['agy']['available'],
                fish=any((p/'.env').is_file() for p in [core.ROOT,core.SOURCE]),
                irodori=(_memory()['availableBytes'] or 0)>=12*1024**3,
                chromium=Path(core.CONFIG.get('browser_executable','')).is_file())


def set_agents(folder,selection,root=ROOT):
    if selection == 'inherit':
        selection = None
    else:
        agent_config.routes(selection)
    workflow.set_agents(folder,selection)
    return availability(folder,root)


def _parse_limit(raw, default=20):
    if raw is None or raw == '':
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError('limit 须为正整数') from exc
    if value < 1:
        raise ValueError('limit 须大于 0')
    return min(200, value)


def list_outfits(character):
    if not isinstance(character, str) or not character.strip():
        raise ValueError('缺少 character 参数')
    cat = core.catalog()
    char = next((c for c in cat.get('characters', []) if c['id'] == character), None)
    if char is None:
        raise ValueError('找不到角色 ' + character)
    idol_id = char['idolId']
    default_id = char.get('defaultOutfit', '')
    items = []
    for item in cat.get('outfits', []):
        if item.get('idolId') != idol_id or not item.get('available'):
            continue
        row = {
            'id': item['id'],
            'name': item.get('name', ''),
            'category': item.get('category', ''),
            'thumbnail': item.get('thumbnail', ''),
        }
        if item.get('nameZh'):
            row['nameZh'] = item['nameZh']
        items.append(row)
    items.sort(key=lambda r: (0 if r['id'] == default_id else 1, r['id']))
    return items


def _stage_actor(entry):
    if not isinstance(entry, dict):
        return None
    return entry.get('who') or entry.get('character')


def _beat_source(beat, key):
    sources = beat.get('_src') or {}
    path = key
    while path:
        if path in sources:
            return sources[path]
        path = path.rpartition('.')[0]
    return None


def _scene_characters(scene):
    found = []
    def add(who):
        if isinstance(who, str) and who and who not in found:
            found.append(who)
    for who in scene.get('cast', []):
        add(who)
    for member in scene.get('legacy', {}).get('cast', []):
        if isinstance(member, dict):
            add(member.get('character') or member.get('idol'))
    for beat in scene.get('beats', []):
        add(beat.get('speaker'))
        for entry in beat.get('act', {}).get('stage', []):
            add(_stage_actor(entry))
        for member in beat.get('legacy', {}).get('cast', []):
            if isinstance(member, dict):
                add(member.get('character') or member.get('idol'))
    return found


def _covers(lock, path):
    """判断锁规则 lock 是否覆盖（等于或是前缀祖先）目标路径 path。"""
    return lock == '*' or lock == path or path.startswith(lock + '.')


def _path_locked(chain):
    return any(_covers(lock, '.'.join(keys) or '*') for obj, keys in chain for lock in obj.get('_lock', []))


def _has_human_or_locked_outfit(sb, scene, beat, character):
    sid = scene['id']
    bid = beat['id']
    stage = beat.get('act', {}).get('stage') or []
    other_has_outfit = False
    for idx, entry in enumerate(stage):
        actor = _stage_actor(entry)
        if actor == character and entry.get('outfit'):
            keys = ['act', 'stage', str(idx), 'outfit']
            chain = [
                (sb, ['scenes', sid, 'beats', bid, *keys]),
                (scene, ['beats', bid, *keys]),
                (beat, keys),
            ]
            if _path_locked(chain):
                return True
            if _beat_source(beat, f'act.stage.{idx}.outfit') == 'human':
                return True
        elif actor != character and entry.get('outfit'):
            other_has_outfit = True
    # 仅当整句/整场或 act 被锁，或在无其他角色衣装时 act.stage 被显式锁住，才停止。
    act_chain = [
        (sb, ['scenes', sid, 'beats', bid, 'act']),
        (scene, ['beats', bid, 'act']),
        (beat, ['act']),
    ]
    if _path_locked(act_chain):
        return True
    if not other_has_outfit:
        stage_keys = ['act', 'stage']
        stage_chain = [
            (sb, ['scenes', sid, 'beats', bid, *stage_keys]),
            (scene, ['beats', bid, *stage_keys]),
            (beat, stage_keys),
        ]
        if _path_locked(stage_chain):
            return True
    return False


def apply_outfit(folder, args):
    scene_id = args.get('scene')
    character = args.get('character')
    outfit_id = args.get('outfit')
    apply_later = bool(args.get('applyLater', False))
    is_preview = bool(args.get('preview', False))
    if not isinstance(scene_id, str) or not scene_id.strip():
        raise ValueError('缺少 scene 参数')
    if not isinstance(character, str) or not character.strip():
        raise ValueError('缺少 character 参数')
    if not isinstance(outfit_id, str) or not outfit_id.strip():
        raise ValueError('缺少 outfit 参数')

    cat = core.catalog()
    char = next((c for c in cat.get('characters', []) if c['id'] == character), None)
    if char is None:
        raise ValueError('找不到角色 ' + character)
    entry = next((o for o in cat.get('outfits', []) if o['id'] == outfit_id), None)
    if entry is None:
        raise ValueError('找不到衣装 ' + outfit_id)
    if entry.get('idolId') != char['idolId']:
        raise ValueError(f'衣装 {outfit_id} 不属于角色 {character}')
    if not entry.get('available'):
        raise ValueError(f'衣装 {outfit_id} 本机不可用')

    sb = model.read(folder / 'storyboard.json')
    start_scene = model.select(sb['scenes'], scene_id)
    start_idx = sb['scenes'].index(start_scene)
    end_idx = len(sb['scenes']) if apply_later else start_idx + 1

    ops = []
    affected_scenes = []
    stopped_at = None
    for s_idx in range(start_idx, end_idx):
        sc = sb['scenes'][s_idx]
        sid = sc['id']
        present = _scene_characters(sc)
        if s_idx > start_idx:
            if character not in present:
                continue
            if any(_has_human_or_locked_outfit(sb, sc, b, character) for b in sc.get('beats', [])):
                stopped_at = sid
                break
        non_narrator = [who for who in present if who != 'narrator']
        if character not in non_narrator:
            non_narrator.append(character)
        allow_all_beats = len(non_narrator) <= 4
        scene_beat_count = 0
        for beat in sc.get('beats', []):
            bid = beat['id']
            stage = beat.get('act', {}).get('stage') or []
            pos = next((i for i, item in enumerate(stage) if _stage_actor(item) == character), None)
            if not allow_all_beats and beat.get('speaker') != character and pos is None:
                continue
            if pos is not None:
                if stage[pos].get('outfit') == outfit_id:
                    continue
                ops.append({
                    'op': 'set',
                    'path': f'scenes/{sid}/beats/{bid}/act/stage/{pos}/outfit',
                    'value': outfit_id,
                })
            else:
                new_stage = [*deepcopy(stage), {'who': character, 'outfit': outfit_id}]
                ops.append({
                    'op': 'set',
                    'path': f'scenes/{sid}/beats/{bid}/act/stage',
                    'value': new_stage,
                })
            scene_beat_count += 1
        if scene_beat_count:
            affected_scenes.append({'scene': sid, 'title': sc.get('title', ''), 'beats': scene_beat_count})

    char_label = char.get('nameZh') or char.get('name') or character
    outfit_label = entry.get('nameZh') or entry.get('name') or outfit_id
    reason = f'批量换装：{char_label} → {outfit_label}' + ('（含后续场）' if apply_later else '')
    payload = {'by': 'human', 'reason': reason, 'ops': ops}
    result = (patch.preview_patch if is_preview else patch.apply_patch)(folder, payload)
    result['affectedScenes'] = affected_scenes
    result['affectedBeats'] = sum(item['beats'] for item in affected_scenes)
    result['stoppedAt'] = stopped_at
    return result


def _placement_beat_locked(sb, scene, beat, order):
    sid = scene['id']
    bid = beat['id']
    stage_keys = ['act', 'stage']
    if _path_locked([
        (sb, ['scenes', sid, 'beats', bid, *stage_keys]),
        (scene, ['beats', bid, *stage_keys]),
        (beat, stage_keys),
    ]):
        return True
    stage = beat.get('act', {}).get('stage') or []
    order_set = set(order)
    for idx, entry in enumerate(stage):
        if _stage_actor(entry) in order_set:
            keys = ['act', 'stage', str(idx), 'x']
            if _path_locked([
                (sb, ['scenes', sid, 'beats', bid, *keys]),
                (scene, ['beats', bid, *keys]),
                (beat, keys),
            ]):
                return True
    return False


def apply_placement(folder, args):
    scene_id = args.get('scene')
    order = args.get('order')
    is_preview = bool(args.get('preview', False))
    if not isinstance(scene_id, str) or not scene_id.strip():
        raise ValueError('缺少 scene 参数')
    if not isinstance(order, list) or not 1 <= len(order) <= 4:
        raise ValueError('order 须包含 1–4 位角色')
    if any(not isinstance(who, str) or not who.strip() or who == 'narrator' for who in order):
        raise ValueError('order 包含无效角色 ID')
    if len(set(order)) != len(order):
        raise ValueError('order 不能包含重复角色')

    sb = model.read(folder / 'storyboard.json')
    sc = model.select(sb['scenes'], scene_id)
    sid = sc['id']
    positions = dict(zip(order, PLACEMENT_SLOTS[len(order)]))

    ops = []
    skipped = []
    skipped_details = []
    for beat in sc.get('beats', []):
        bid = beat['id']
        if _placement_beat_locked(sb, sc, beat, order):
            skipped.append(bid)
            skipped_details.append({'beat': bid, 'reason': '该句站位已锁定'})
            continue
        old_stage = beat.get('act', {}).get('stage') or []
        pos_map = {}
        for idx, entry in enumerate(old_stage):
            actor = _stage_actor(entry)
            if actor and actor not in pos_map:
                pos_map[actor] = idx
        if all(who in pos_map for who in order):
            for who in order:
                idx = pos_map[who]
                target_x = positions[who]
                if old_stage[idx].get('x') != target_x:
                    ops.append({
                        'op': 'set',
                        'path': f'scenes/{sid}/beats/{bid}/act/stage/{idx}/x',
                        'value': target_x,
                    })
        else:
            new_stage = deepcopy(old_stage)
            changed = False
            for who in order:
                target_x = positions[who]
                if who in pos_map:
                    idx = pos_map[who]
                    if new_stage[idx].get('x') != target_x:
                        new_stage[idx]['x'] = target_x
                        changed = True
                else:
                    new_stage.append({'who': who, 'x': target_x})
                    changed = True
            if changed:
                ops.append({
                    'op': 'set',
                    'path': f'scenes/{sid}/beats/{bid}/act/stage',
                    'value': new_stage,
                })

    reason = f'调整站位：{sid}（{"、".join(order)}）'
    payload = {'by': 'human', 'reason': reason, 'ops': ops, 'autoLock': False}
    result = (patch.preview_patch if is_preview else patch.apply_patch)(folder, payload)
    result['positions'] = positions
    result['skipped'] = skipped
    result['skippedDetails'] = skipped_details
    return result


def request(method,route,args,root=ROOT):
    root=Path(root)
    if method=='GET' and route=='productions':
        fields='id title mode scenes beats voiced stale outdated blocked updatedAt'.split()
        return [{k:v for k,v in runner.summary(p.parent).items() if k in fields}
                for p in sorted((root/'productions').glob('*/storyboard.json'))]
    identity=args.get('id')
    if method=='POST' and route=='import':
        path=args.get('path')
        kind=args['kind']
        if path:
            source=(root/path).resolve()
            allowed={'project':[root/'projects'],'markup':[root/'productions',root/'inputs'],
                     'bilingual':[root/'productions',root/'inputs']}.get(kind,[])
            if kind=='project' and len(Path(path).parts)==1 and not Path(path).suffix:
                path=model.safe_id(path)
            elif not any(source.is_relative_to(d.resolve()) for d in allowed) or source.suffix.lower() not in {'project':{'.json'},'markup':{'.txt'},'bilingual':{'.md'}}[kind]:
                raise ValueError('导入路径须位于对应台本或工程目录')
            else:
                path=source
        return import_production(identity,kind,path,args.get('text'),root,
                                 revision_of=args.get('revisionOf'),voice_reuse=args.get('voiceReuse'))
    if method=='POST' and route=='clone':
        return clone_production(args['from'],identity,voice_reuse=args.get('voiceReuse'),root=root)
    if method=='GET' and route=='agents':
        return availability(load_folder(identity,root) if identity else None,root)
    if method=='GET' and route=='outfits':
        return list_outfits(args.get('character'))
    if method=='POST' and route=='new':
        folder=workflow.create(root,args)
        auto=model.read(folder/'storyboard.json')['mode']!='manual' and args.get('source')!='owned_draft'
        return {'id':folder.name,**(launch(folder,{}) if auto else {})}
    folder=load_folder(identity,root)
    if method=='POST' and route=='agents':
        return set_agents(folder,args['set'],root)
    if method=='GET':
        if route=='production':
            with model.guard(folder):
                view=ai_state.status_view(folder,runner.state_of(folder))
                beats=view['beats']
                # 时间轴刻度用：每句每阶段只给状态，不给哈希
                stages={b:{k:v.get('status') for k,v in s.items() if isinstance(v,dict)} for b,s in beats.items()}
                board=model.read(folder/'storyboard.json')
                return dict(sb=board,state=runner.summary(folder),stages=stages,agents=agent_config.primary(root,board),
                            sceneStages=view['scenes'],projectId=identity)
        if route=='tickets':
            return router.tickets(folder,str(args.get('open','')).lower() in ('1','true'),
                                  notes=str(args.get('notes','')).lower() in ('1','true'))
        if route=='resolved':
            return model.read(folder/'resolved.json')[args['scene']]
        if route=='events':
            return events.since(folder,int(args.get('since',0)))
        if route=='precheck':
            from .agents import render
            return render.precheck(folder)
        if route=='revisions':
            return history.list_revisions(folder,_parse_limit(args.get('limit',20)))
    if method=='POST':
        if route=='patch':
            return (patch.preview_patch if args.get('preview') else patch.apply_patch)(folder,args['patch'])
        if route=='rollback':
            return {'revision':patch.rollback(folder,args['revision'])['revision']}
        if route=='undo':
            return patch.undo(folder)
        if route=='redo':
            return patch.redo(folder)
        if route=='outfit':
            return apply_outfit(folder,args)
        if route=='placement':
            return apply_placement(folder,args)
        if route=='run':
            return launch(folder,args)
        if route=='cancel':
            return control.cancel(folder,args.get('runId'))
        if route=='ticket':
            return {'ticket':router.submit(folder,args['text'],args['scope'])}
        if route=='ticket/resolve':
            return {'ticket':router.resolve(folder,args['ticket'],args['action'],args.get('assignee'),args.get('text'))}
        if route=='approve':
            sid=args['scene']
            gate=runner.summary(folder)['release'].get(sid)
            if not gate or gate['status'] in ('pending','paused','needs-listen'):
                raise ValueError('须先完成本场并处理未结工单')
            events.emit(folder,{'scene':sid},'approve','done','人工放行','human')
            router.background(workflow.finish,folder)
            return runner.summary(folder)['release'][sid]
        if route=='export':
            from .agents import render
            return render.export(folder,args.get('force',False))
        if route=='playback' and args.get('status')=='ended':
            model.select(model.read(folder/'storyboard.json')['scenes'],args['scene'])
            events.emit(folder,{'scene':args['scene']},'playback','ended','本场播放结束')
            router.background(workflow.finish,folder)
            return {}
    raise ValueError('未知 v11 路由')


def dispatch(handler,method,route,args):
    name=route.removeprefix('/api/v11/')
    if method=='GET' and name=='events' and 'text/event-stream' in handler.headers.get('Accept',''):
        folder=load_folder(args['id'],ROOT)
        seq=int(handler.headers.get('Last-Event-ID') or args.get('since',0))
        handler.send_response(200)
        handler.send_header('Content-Type','text/event-stream; charset=utf-8')
        handler.send_header('Cache-Control','no-cache')
        handler.end_headers()
        heartbeat=0
        try:
            while True:
                for e in events.since(folder,seq):
                    seq=e['seq']
                    data=json.dumps(e,ensure_ascii=False)
                    handler.wfile.write(f'id: {seq}\ndata: {data}\n\n'.encode())
                if time.monotonic()>=heartbeat:
                    handler.wfile.write(b': keepalive\n\n')
                    heartbeat=time.monotonic()+10
                handler.wfile.flush()
                time.sleep(.35)
        except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):
            return
    return handler.send_json(request(method,name,args,ROOT))
