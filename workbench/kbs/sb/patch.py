"""补丁先在副本上验证，再提交分镜与可回退快照。"""
from copy import deepcopy
from datetime import datetime
import re
from . import history,model,readable
from . import semantics
from kbs import assets
from kbs.lore import storyboard as lore
from kbs.pipeline import events
import review


_FACE_CUE_KEYS = frozenset(model.SCHEMA['$defs']['beat']['properties']['face']['properties']['cues']['items']['properties'])
_PAGE_AT_RE = re.compile(r'^page:([1-9][0-9]*)$')


def _now():
    return datetime.now().astimezone().isoformat(timespec='microseconds')


def _beat_pages(beat, measured):
    pages = beat.get('sub', {}).get('pages')
    if isinstance(pages, list):
        return pages
    return (measured or {}).get(beat['id'], {}).get('captionCues') or []


def _restore_beat_cues(beat, measured):
    """按当前字幕页校验归档的 face.cues，越界条目丢弃并报告。"""
    archived = beat.get('actingCuesArchived')
    if not isinstance(archived, dict) or not archived.get('cues'):
        raise ValueError('没有可恢复的已归档 actingCues')
    sub_pages = beat.get('sub', {}).get('pages')
    meas = (measured or {}).get(beat['id']) or {}
    if isinstance(sub_pages, list):
        page_count = len(sub_pages)
    elif 'captionCues' in meas and isinstance(meas['captionCues'], list):
        page_count = len(meas['captionCues'])
    else:
        page_count = 1
    duration = meas.get('duration') or meas.get('audioDuration')
    restored, dropped = [], []
    for raw_cue in archived['cues']:
        if not isinstance(raw_cue, dict):
            dropped.append({'cue': deepcopy(raw_cue), 'reason': '归档条目格式无效'})
            continue
        reason = None
        if 'cue' in raw_cue:
            idx = raw_cue['cue']
            if type(idx) is not int or not 0 <= idx < page_count:
                reason = f'字幕页下标 {idx} 越界（当前共 {page_count} 页）'
        elif 'page' in raw_cue:
            pg = raw_cue['page']
            if type(pg) is not int or not 1 <= pg <= page_count:
                reason = f'字幕页码 {pg} 越界（当前共 {page_count} 页）'
        elif 'at' in raw_cue:
            at = raw_cue['at']
            if isinstance(at, str):
                m = _PAGE_AT_RE.fullmatch(at)
                if m:
                    pg = int(m[1])
                    if not 1 <= pg <= page_count:
                        reason = f'字幕页锚点 {at} 越界（当前共 {page_count} 页）'
                elif at.startswith('t:') and duration is not None:
                    try:
                        t = float(at[2:])
                        if t < 0 or t > float(duration):
                            reason = f'时间锚点 {at} 越界（时长 {duration}s）'
                    except ValueError:
                        reason = f'时间锚点 {at} 无效'
            elif isinstance(at, (int, float)) and not isinstance(at, bool) and duration is not None:
                if at < 0 or float(at) > float(duration):
                    reason = f'时间锚点 {at} 越界（时长 {duration}s）'
        if reason is not None:
            dropped.append({'cue': deepcopy(raw_cue), 'reason': reason})
            continue
        cleaned = {k: deepcopy(v) for k, v in raw_cue.items() if k in _FACE_CUE_KEYS}
        if not str(cleaned.get('note', '')).strip():
            cleaned['note'] = str(raw_cue.get('reason') or '确认沿用归档演出')
        restored.append(cleaned)
    return restored, dropped


def _should_preserve_beat_cues(old_beat, new_beat, measured):
    old_ja, new_ja = old_beat['sub']['ja'], new_beat['sub']['ja']
    old_zh, new_zh = old_beat['sub']['zh'], new_beat['sub']['zh']
    if not review.only_punct_or_ws_changed(old_ja, new_ja, old_zh, new_zh):
        return False
    old_sub_pages = old_beat.get('sub', {}).get('pages')
    new_sub_pages = new_beat.get('sub', {}).get('pages')
    if isinstance(old_sub_pages, list) or isinstance(new_sub_pages, list):
        return review.same_caption_pages(_beat_pages(old_beat, measured), _beat_pages(new_beat, measured))
    meas = (measured or {}).get(old_beat['id']) or {}
    old_cues = meas.get('captionCues')
    if not old_cues or old_zh == new_zh:
        return True
    if meas.get('audio') and meas.get('speechSegments'):
        try:
            from kbs.pipeline.runner import align
            line = {'id': new_beat['id'], 'text': new_ja, 'translation': new_zh,
                    'postGap': new_beat.get('timing', {}).get('post', 0)}
            realigned = align(line, meas, 'auto').get('captionCues') or []
            return review.same_caption_pages(old_cues, realigned)
        except Exception:
            return False
    return len(old_cues) == 1 and review.strip_punct_ws(old_cues[0].get('text', '')) == review.strip_punct_ws(new_zh)


def nested_locks(obj):
    return bool(obj.get('_lock')) or any(nested_locks(c) for k in ('scenes','beats') for c in obj.get(k, []))


def path_schema(spec, parts):
    if '$ref' in spec:
        spec = model.SCHEMA['$defs'][spec['$ref'].split('/')[-1]]
    if not parts:
        return spec
    if 'anyOf' in spec:
        for option in spec['anyOf']:
            child = path_schema(option, parts)
            if child is not None:
                return child
        return None
    key, *rest = parts
    if spec.get('type') == 'array':
        return path_schema(spec['items'], rest) if key.isascii() and key.isdecimal() else None
    child = spec.get('properties', {}).get(key, spec.get('additionalProperties'))
    return path_schema(child, rest) if isinstance(child, dict) and not child.get('readOnly') else None


def stamp(obj, key, by, autolock, reason=None):
    reasons = obj.setdefault("_why", {})
    for path in list(reasons):
        if path == key or path.startswith(key + "."):
            del reasons[path]
    if reason:
        reasons[key] = reason
    sources = obj.setdefault('_src', {})
    for child in list(sources):
        if child.startswith(key + '.'):
            del sources[child]
    sources[key] = by
    locks = obj.setdefault('_lock', [])
    if by == 'human' and autolock and key not in locks:
        locks.append(key)


def position(items, op):
    if 'before' in op and 'after' in op:
        raise ValueError('只能指定一个插入位置')
    for field in ('before','after'):
        if field in op:
            return items.index(model.select(items, op[field])) + (field == 'after')
    return len(items)


def edit(sb, op, by, clean, measured=None, *, autolock=None):
    kind = op['op']
    auto = sb.get('autoLockHuman', True) if autolock is None else autolock
    if kind in ('set','unset','lock','unlock'):
        path = op['path']
        chain = model.owner(sb, path)
        obj, keys = chain[-1]
        if not keys:
            keys = ['*']
        key = '.'.join(keys)
        if keys[0] in ('id','sb','scenes','beats','legacy') or keys == ['*'] and kind in ('set','unset'):
            raise ValueError('该字段需要结构操作 ' + path)
        if kind == 'unlock' and by != 'human' or by != 'human' and model.locked(chain):
            return path, '被锁定，只有 human 可解除'
        if kind == 'set' and (keys == ['face', 'cues'] or keys == ['actingCues']) and op.get('value') == 'restore':
            if 'sub' not in obj:
                raise ValueError('actingCues restore 只能作用于台词 beat')
            old = deepcopy(model.get(obj, ['face', 'cues']))
            restored, dropped = _restore_beat_cues(obj, measured)
            obj.setdefault('face', {})['cues'] = restored
            obj.pop('cuesInvalidated', None)
            stamp(obj, 'face.cues', by, auto, op.get('reason'))
            return dict(op, old=old, value=restored, restored=restored, dropped=dropped), None
        old = deepcopy(model.get(obj, keys))
        keyspec = model.SCHEMA if obj is sb else model.SCHEMA['$defs']['scene' if 'beats' in obj else 'beat']
        spec = path_schema(keyspec, keys)
        if key != '*' and spec is None:
            raise ValueError('未知字段路径 ' + path)
        if kind == 'lock':
            if key not in obj.setdefault('_lock', []):
                obj['_lock'].append(key)
        elif kind == 'unlock':
            obj['_lock'] = [k for k in obj.get('_lock', []) if k != key]
        else:
            unset = kind == 'unset' or op['value'] is None
            if not unset:
                op = {**op, 'value': clean(op['value'], spec, path)}
            model.assign(obj, keys, None if unset else op['value'], unset=unset)
            stamp(obj, key, by, auto, op.get("reason"))
            if 'sub' in obj and keys[:2] == ['face', 'cues']:
                obj.pop('cuesInvalidated', None)
        if kind in ('lock','unlock') and op.get('reason'):
            obj.setdefault('_why',{})[key]=op['reason']
        return dict(op, old=old), None

    is_scene = kind.endswith('_scene')
    if kind not in ('insert_scene','insert_beat','delete_scene','delete_beat','move_beat'):
        raise ValueError('未知操作 ' + str(kind))
    if 'path' in op:
        bits = op['path'].split('/')
        if bits[0] != 'scenes' or not all(bits) or (
                len(bits) != 2 if is_scene or kind == 'insert_beat' else len(bits) != 4 or bits[2] != 'beats'):
            raise ValueError('结构路径无效 ' + op['path'])
        op = {**op, 'scene':bits[1], **({'beat':bits[3]} if len(bits)>3 else {})}
    scene = None if is_scene else model.select(sb['scenes'], op['scene'])
    parent = sb if is_scene else scene
    collection = 'scenes' if is_scene else 'beats'
    items = parent[collection]
    base = 'scenes' if is_scene else 'scenes/'+scene['id']+'/beats'
    if kind.startswith('insert'):
        item = op['value']
        if not isinstance(item, dict):
            raise ValueError('插入值须为对象')
        item = deepcopy(item)
        children = item.get('beats', []) if is_scene else []
        if not isinstance(children, list) or any(not isinstance(b, dict) for b in children):
            raise ValueError('beats 须为对象数组')
        if by != 'human' and any({'_lock','_src','_why','legacy'} & record.keys() for record in [item,*children]):
            raise ValueError('结构操作不能伪造来源或锁')
        item.setdefault('id', model.scene_id(items) if is_scene else model.beat_id(scene))
        if is_scene:
            item.setdefault('beats', [])
            for beat in children:
                if 'id' not in beat:
                    beat['id'] = model.beat_id({'id':item['id'], 'beats':[b for b in children if 'id' in b]})
    else:
        item = model.select(items, op.get('scene' if is_scene else 'beat') or op.get('id'))
    path = base+'/'+item['id']
    chain = [(sb, path.split('/'))]
    if scene is not None:
        chain.append((scene, ['beats',item['id']]))
    if by != 'human' and (model.locked(chain) or not kind.startswith('insert') and nested_locks(item)):
        return path, '结构操作涉及锁定对象'
    if kind.startswith('insert'):
        item = clean(item, model.SCHEMA['$defs']['scene' if is_scene else 'beat'], path)
        op = {**op, 'value': deepcopy(item)}
        for beat in item.get('beats', []):
            for key in beat.keys() - {'id','_lock','_src','_why','legacy'}:
                stamp(beat,key,by,auto,op.get('reason'))
    if kind.startswith('delete'):
        items.remove(item)
    elif kind == 'move_beat':
        dest = model.select(sb['scenes'], op.get('toScene', scene['id']))
        if by != 'human' and model.locked([(sb,['scenes',dest['id'],'beats',item['id']]),(dest,['beats',item['id']])]):
            return path, '目标场景已锁定'
        items.remove(item)
        dest['beats'].insert(position(dest['beats'],op), item)
    else:
        for key in list(item):
            if key not in ('id','_src','_why','_lock','beats','legacy'):
                stamp(item,key,by,auto,op.get("reason"))
        items.insert(position(items,op), item)
    parent.setdefault('_src', {})[collection+'.'+item['id']] = by
    if op.get('reason'):
        parent.setdefault('_why', {})[collection+'.'+item['id']] = op['reason']
    return {**op,'id':item['id']}, None


def compile_candidate(before, after, measured):
    from .compile import build, compile_scene
    top = (before.keys() | after.keys()) - {'scenes','_src','_why','_lock'}
    if any(before.get(key) != after.get(key) for key in top):
        build(after, measured)
        return
    existing = {s['id']:s for s in before['scenes']}
    for scene in after['scenes']:
        if scene != existing.get(scene['id']):
            # Assets are resolved separately. Automatic BGM selection happens at publish.
            compile_scene(after, scene, measured, bgm='')


def simulate(sb, patch, root=model.ROOT, measured=None, brief=None):
    after,result,_ = simulate_with_requests(sb, patch, root, measured, brief)
    return after,result


def simulate_with_requests(sb, patch, root, measured, brief=None):
    if patch.get('by') not in model.ACTORS or not isinstance(patch.get('reason'),str) or not patch['reason'].strip() or not isinstance(patch.get('ops'),list):
        raise ValueError('补丁必须指定 by、reason、ops')
    result = deepcopy(sb)
    from kbs.pipeline.graph import changes

    applied, rejected, warnings, requests = [], list(patch.get('filtered', [])), [], []
    catalogue = semantics.Catalogue(root)
    measured = measured or {}
    baseline = None
    explicit_cues_beats = set()
    restored_reports = []
    for op in patch['ops']:
        candidate = deepcopy(result)
        dropped = []
        kind = op.get('op') if isinstance(op,dict) else None
        path = (op.get('path') or '/'.join(str(op[k]) for k in ('scene','beat') if k in op)
                or '') if isinstance(op,dict) else ''
        locations = []

        def clean(value, spec, location):
            value = model.clean_value(value, spec, location, dropped)
            locations.append(location)
            return value

        try:
            if not isinstance(kind,str) or not isinstance(path,str):
                raise ValueError('操作须指定有效的 op 和路径')
            if 'reason' in op and not isinstance(op['reason'],str):
                raise ValueError('操作理由须为文字')
            item, reason = edit(candidate, op, patch['by'], clean, measured=measured,
                                autolock=False if patch.get('autoLock') is False else None)
            if reason:
                rejected.append(dict(op=kind,path=item,reason=reason))
                continue
            model.validate(candidate,check_tags=False)
            if baseline is None:
                baseline = set(semantics.issues(result))
            issues = list(semantics.issues(candidate))
            asset_errors = []
            for problem in issues:
                location, message, asset = problem
                if problem not in baseline or kind=='set' and (location==path or location.startswith(path+'/')):
                    if asset:
                        asset_errors.append(assets.MissingAsset(*asset, location=location))
                    else:
                        raise ValueError(location + ' ' + message)
            for location in locations:
                value=item['value']
                fixed = assets.director_value(location.split('/'), value, catalogue,asset_errors)
                if not asset_errors and fixed != value:
                    owner, keys = model.owner(candidate,location)[-1]
                    if keys:
                        model.assign(owner,keys,fixed)
                    else:
                        owner.update(assets.director_value(location.split('/'),owner,catalogue))
                    item['value'] = fixed
            compile_candidate(result, candidate, measured)
            if asset_errors:
                raise asset_errors[0]
        except (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError) as exc:
            if isinstance(exc, assets.MissingAsset):
                bits = (exc.location or path).split('/')
                request = dict(kind=exc.kind, want=exc.want, why=op.get('reason') or patch['reason'])
                requests.append((bits[1] if len(bits)>1 and bits[0]=='scenes' else op.get('scene'), request))
            detail = str(exc)
            if not isinstance(exc, ValueError):
                detail = type(exc).__name__ + ': ' + detail
            rejected.append(dict(op=kind,path=path,reason=detail))
            continue
        result = candidate
        baseline = set(issues)
        applied.append(item)
        warnings.extend(dropped)
        parts = path.split('/')
        if len(parts) >= 5 and parts[0] == 'scenes' and parts[2] == 'beats':
            bid = parts[3]
            if (parts[4:6] == ['face', 'cues'] or parts[4:5] == ['actingCues']) and kind in ('set', 'unset'):
                explicit_cues_beats.add(bid)
                if 'restored' in item:
                    restored_reports.append({
                        'scene': parts[1], 'beat': bid,
                        'restored': item['restored'], 'dropped': item['dropped'],
                    })
                    for drop in item['dropped']:
                        warnings.append(dict(path=path, reason='恢复归档时丢弃越界条目：' + drop['reason']))
    notes = dict(assetRequests=[request for _,request in requests])
    if restored_reports:
        notes['restoredActingCues'] = restored_reports
    # 改词后演出区间失效保护：sub.ja / sub.zh 变更且原有 face.cues 未被显式重写时校验并归档。
    old_beats = {b['id']: b for scene in sb['scenes'] for b in scene['beats']}
    for scene in result['scenes']:
        for beat in scene['beats']:
            bid = beat['id']
            old_beat = old_beats.get(bid)
            if old_beat is None or bid in explicit_cues_beats:
                continue
            old_cues = deepcopy(old_beat.get('face', {}).get('cues') or [])
            if not old_cues:
                continue
            if old_beat['sub']['ja'] == beat['sub']['ja'] and old_beat['sub']['zh'] == beat['sub']['zh']:
                continue
            if _should_preserve_beat_cues(old_beat, beat, measured):
                continue
            beat['actingCuesArchived'] = {
                'cues': old_cues,
                'reason': 'text-or-translation-changed',
                'at': _now(),
                'by': patch['by'],
                'textBefore': old_beat['sub']['ja'],
                'translationBefore': old_beat['sub']['zh'],
            }
            beat.setdefault('face', {})['cues'] = []
            beat['cuesInvalidated'] = True
            cue_path = f"scenes/{scene['id']}/beats/{bid}/face/cues"
            warnings.append(dict(path=cue_path, reason='台词或字幕已改，原有句内演出区间已作废归档'))
            notes.setdefault('cuesInvalidated', []).append({'scene': scene['id'], 'beat': bid})
    if patch['by']=='human':
        old = {b['id']:b['sub']['ja'] for scene in sb['scenes'] for b in scene['beats']}
        for scene in result['scenes']:
            for beat in scene['beats']:
                bid=beat['id']
                if bid not in old or old[bid]==beat['sub']['ja']:
                    continue
                path=f"scenes/{scene['id']}/beats/{bid}/sub/ja"
                for _,message in lore.issues(scene,brief or {},beat,human=True):
                    warnings.append(dict(path=path,reason=message))
                    notes.setdefault('script',[]).append(
                        dict(scope=dict(scene=scene['id'],beat=bid),text=message))
    return result, dict(applied=applied,rejected=rejected,warnings=warnings,notes=notes,
                        revision=None,stale=changes(sb,result)), requests


def preview_patch(folder, patch):
    with model.guard(folder):
        before = model.read(folder/'storyboard.json')
        after, result = simulate(before, patch, folder.parent.parent,
                                 model.read(folder/'takes/measured.json',{}),model.read(folder/'brief.json',{}))
        result['changes'] = readable.describe(before, after, result['applied'])
        return result


def commit(folder, before, after, result, reason, by, *, retake_scope=None, history_extra=None, after_raw=None):
    from kbs.pipeline.runner import refresh
    from kbs.pipeline.workflow import migrate_stages
    from .compile import build
    measured = model.read(folder/'takes/measured.json',{})
    # 在快照和写盘前也检查编译约束（例如单句舞台人数）。
    build(after,measured)
    prior = {s['id']:s for s in before['scenes']}
    policy = {'agents','budget'}
    global_change = any(before.get(k)!=v for k,v in after.items()
                        if k not in {'scenes','_src','_lock','_why'}|policy)
    edited = {s['id'] for s in after['scenes'] if global_change or s!=prior.get(s['id'])}
    ordered_edited = [s['id'] for s in after['scenes'] if s['id'] in edited]
    migrate_stages(folder)
    extra = dict(history_extra or {})
    extra.setdefault('scenes', ordered_edited)
    if 'changeCount' not in extra:
        extra['changeCount'] = len(result.get('changes') or result.get('applied') or [])
    revision = history.write_revision(folder,after,result,reason,by,extra=extra,after_raw=after_raw)
    refresh(folder, after, result['stale'], edited, retake_scope=retake_scope)
    events.emit(folder, {}, 'patch', 'done', reason, by)
    result['revision'] = revision
    return result


def apply_patch(folder, patch, *, retake_scope=None):
    with model.guard(folder):
        before = model.read(folder/'storyboard.json')
        after, result, requests = simulate_with_requests(before, patch, folder.parent.parent,
            model.read(folder/'takes/measured.json',{}),model.read(folder/'brief.json',{}))
        result['changes'] = readable.describe(before, after, result['applied'])
        if result['applied']:
            commit(folder,before,after,result,patch['reason'],patch['by'],retake_scope=retake_scope)
            from kbs import router
            for note in result['notes'].get('script',[]):
                router.note(folder,note['scope'],note['text'],'script','rule')
            for sid,request in requests:
                assets.request(folder,sid,**request)
        return result


def _rollback_locked(folder, revision, *, reason=None, history_extra=None):
    from kbs.pipeline.graph import changes
    model.safe_id(revision)
    before = model.read(folder/'storyboard.json')
    snapshot = folder/'history'/f'{revision}.json'
    after = model.read(snapshot)
    if after is None:
        raise ValueError('快照不存在')
    raw_after = snapshot.read_bytes()
    manifest = model.read(history.manifest_path(snapshot))
    if revision.endswith(history.REVISION_SUFFIX) and (
            not isinstance(manifest,dict) or history.digest(raw_after)!=manifest.get('before_sha256')):
        raise ValueError('快照与修订清单不一致')
    diff_changes = readable.describe(before, after)
    extra = dict(history_extra or {})
    extra.setdefault('changeCount', len(diff_changes))
    return commit(folder, before, after, {'stale': changes(before, after), 'changes': diff_changes},
                  reason or ('回退 '+revision), 'human', history_extra=extra, after_raw=raw_after)


def rollback(folder, revision):
    with model.guard(folder):
        return _rollback_locked(folder, revision)


def undo(folder):
    with model.guard(folder):
        target = history.undo_target(folder)
        if target is None:
            raise ValueError('没有可以撤销的操作')
        _, entry = target
        target_rev = entry['revision']
        orig_reason = entry['reason']
        res = _rollback_locked(folder, target_rev, reason='撤销：' + orig_reason,
                               history_extra={'undoOf': target_rev})
        return {
            'revision': res['revision'],
            'undone': {'revision': target_rev, 'reason': orig_reason},
            'changes': res['changes'],
        }


def redo(folder):
    with model.guard(folder):
        target = history.redo_target(folder)
        if target is None:
            raise ValueError('没有可以重做的操作')
        _, entry = target
        undo_rev = entry['revision']
        orig_reason = entry['reason'].removeprefix('撤销：')
        res = _rollback_locked(folder, undo_rev, reason='重做：' + orig_reason,
                               history_extra={'redoOf': undo_rev})
        return {
            'revision': res['revision'],
            'redone': {'revision': undo_rev, 'reason': orig_reason},
            'changes': res['changes'],
        }
