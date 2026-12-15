"""SHA-256 manifests for storyboard revisions. Legacy snapshots precede the chain."""
from datetime import datetime
from hashlib import sha256
import time
import uuid

from . import model


MANIFEST_SUFFIX='.manifest.json'
REVISION_SUFFIX='-v1'


def digest(raw):
    return sha256(raw).hexdigest()


def snapshots(folder):
    return sorted(p for p in (folder/'history').glob('*.json') if not p.name.endswith(MANIFEST_SUFFIX))


def manifest_path(snapshot):
    return snapshot.with_name(snapshot.stem+MANIFEST_SUFFIX)


def _iso_from_timestamp(ts):
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec='seconds')


def _revision_at(snapshot, record=None):
    if isinstance(record, dict) and isinstance(record.get('at'), str) and record['at']:
        return record['at']
    prefix = snapshot.stem.split('-', 1)[0]
    if prefix.isascii() and prefix.isdecimal() and len(prefix) >= 15:
        try:
            return _iso_from_timestamp(int(prefix) / 1e9)
        except (OSError, OverflowError, ValueError):
            pass
    try:
        return _iso_from_timestamp(snapshot.stat().st_mtime)
    except OSError:
        return ''


def _scenes_from_ops(ops):
    found = []
    for op in ops or ():
        if not isinstance(op, dict):
            continue
        path = str(op.get('path') or '')
        parts = path.split('/') if path else []
        if len(parts) >= 2 and parts[0] == 'scenes' and parts[1]:
            if parts[1] not in found:
                found.append(parts[1])
        elif len(parts) >= 1 and parts[0].startswith('s') and parts[0][1:].isdecimal():
            if parts[0] not in found:
                found.append(parts[0])
    return found


def read_entry(snapshot):
    """读取单条修订记录，向后兼容旧清单及无清单的历史快照。"""
    manifest = manifest_path(snapshot)
    record = model.read(manifest) if manifest.is_file() else None
    if isinstance(record, dict):
        ops = record.get('ops') if isinstance(record.get('ops'), list) else []
        scenes = record.get('scenes') if isinstance(record.get('scenes'), list) else _scenes_from_ops(ops)
        change_count = record.get('changeCount') if isinstance(record.get('changeCount'), int) else len(ops)
        undo_of = record.get('undoOf') if isinstance(record.get('undoOf'), str) and record.get('undoOf') else None
        redo_of = record.get('redoOf') if isinstance(record.get('redoOf'), str) and record.get('redoOf') else None
        return {
            'revision': snapshot.stem,
            'at': _revision_at(snapshot, record),
            'by': record.get('actor') or 'human',
            'reason': record.get('summary') or '',
            'scenes': list(scenes),
            'changeCount': change_count,
            'undo': bool(undo_of),
            'undoOf': undo_of,
            'redoOf': redo_of,
            'legacy': False,
        }
    return {
        'revision': snapshot.stem,
        'at': _revision_at(snapshot),
        'by': 'human',
        'reason': '历史快照',
        'scenes': [],
        'changeCount': 0,
        'undo': False,
        'undoOf': None,
        'redoOf': None,
        'legacy': True,
    }


def list_revisions(folder, limit=20):
    """按最新在前返回修订列表，兼容旧清单。"""
    limit = max(1, min(200, int(limit)))
    items = []
    for snapshot in reversed(snapshots(folder)):
        entry = read_entry(snapshot)
        items.append({
            'revision': entry['revision'],
            'at': entry['at'],
            'by': entry['by'],
            'reason': entry['reason'],
            'scenes': entry['scenes'],
            'changeCount': entry['changeCount'],
            'undo': entry['undo'],
        })
        if len(items) >= limit:
            break
    return items


def undo_target(folder):
    """沿历史栈计算当前可撤销的最近一条有效修订（支持连续多次 undo）。"""
    all_snaps = snapshots(folder)
    if not all_snaps:
        return None
    by_rev = {}
    stack = []
    for snap in all_snaps:
        entry = read_entry(snap)
        pair = (snap, entry)
        by_rev[entry['revision']] = pair
        if entry['undoOf']:
            target_id = entry['undoOf']
            for idx in range(len(stack) - 1, -1, -1):
                if stack[idx][1]['revision'] == target_id:
                    stack.pop(idx)
                    break
        elif entry['redoOf']:
            undone_pair = by_rev.get(entry['redoOf'])
            orig_id = undone_pair[1]['undoOf'] if undone_pair else None
            orig_pair = by_rev.get(orig_id) if orig_id else None
            stack.append(orig_pair or pair)
        else:
            stack.append(pair)
    return stack[-1] if stack else None


def redo_target(folder):
    """仅当最新一条修订本身是 undo 时返回该修订，供 redo 回退。"""
    all_snaps = snapshots(folder)
    if not all_snaps:
        return None
    latest = all_snaps[-1]
    entry = read_entry(latest)
    if entry['undoOf']:
        return latest, entry
    return None


def write_revision(folder,after,result,reason,actor,*,extra=None,after_raw=None):
    board=folder/'storyboard.json'
    before_raw=board.read_bytes()
    after_raw=model.encode(after) if after_raw is None else after_raw
    existing=snapshots(folder)
    clock=time.time_ns()
    prior_hash=None
    if existing:
        last=existing[-1]
        latest=last.stem.split('-',1)[0]
        if latest.isdecimal():
            clock=max(clock,int(latest)+1)
        manifest=manifest_path(last)
        if manifest.is_file():
            last_record=model.read(manifest)
            if last_record.get('after_sha256')!=digest(before_raw):
                raise ValueError('分镜与上一修订不一致，运行 prod verify-history')
            prior_hash=digest(manifest.read_bytes())
        elif last.stem.endswith(REVISION_SUFFIX):
            raise ValueError('修订清单缺失，运行 prod verify-history')
    identity=f'{clock}-{uuid.uuid4().hex[:8]}{REVISION_SUFFIX}'
    snapshot=folder/'history'/f'{identity}.json'
    manifest=manifest_path(snapshot)
    ops=[{'op':op['op'],'path':op.get('path') or '/'.join(
        str(op[k]) for k in ('scene','id') if k in op)}
        for op in result.get('applied',[])]
    extra=extra or {}
    scenes=extra.get('scenes')
    if scenes is None:
        scenes=_scenes_from_ops(ops)
    change_count=extra.get('changeCount')
    if change_count is None:
        change_count=len(ops)
    record=dict(schema_version='1.0',revision=identity,actor=actor,summary=reason,ops=ops,
                at=datetime.now().astimezone().isoformat(timespec='seconds'),
                scenes=list(scenes),changeCount=int(change_count),
                before_sha256=digest(before_raw),after_sha256=digest(after_raw),
                previous_manifest_sha256=prior_hash)
    for opt in ('undoOf','redoOf'):
        if extra.get(opt):
            record[opt]=extra[opt]
    try:
        model.write_bytes(snapshot,before_raw)
        model.write(manifest,record)
        model.write_bytes(board,after_raw)
    except (OSError,ValueError):
        manifest.unlink(missing_ok=True)
        snapshot.unlink(missing_ok=True)
        raise
    return identity


def verify(folder):
    errors=[]
    checked=[]
    legacy=[]
    previous_hash=None
    previous_after=None
    history=snapshots(folder)
    names={path.stem for path in history}
    for manifest in sorted((folder/'history').glob('*'+MANIFEST_SUFFIX)):
        identity=manifest.name.removesuffix(MANIFEST_SUFFIX)
        if identity not in names:
            errors.append(f'{identity}: snapshot missing')
    for snapshot in history:
        identity=snapshot.stem
        manifest=manifest_path(snapshot)
        if not manifest.is_file():
            if identity.endswith(REVISION_SUFFIX) or checked:
                errors.append(f'{identity}: manifest missing')
            else:
                legacy.append(identity)
            continue
        checked.append(identity)
        try:
            raw=manifest.read_bytes()
            record=model.read(manifest)
            if not isinstance(record,dict):
                raise ValueError('manifest must be an object')
        except (OSError,ValueError) as exc:
            errors.append(f'{identity}: {exc}')
            continue
        before=record.get('before_sha256')
        expected={'schema_version':'1.0','revision':identity,
                  'previous_manifest_sha256':previous_hash,'before_sha256':digest(snapshot.read_bytes())}
        for key,value in expected.items():
            if key not in record or record[key]!=value:
                errors.append(f'{identity}: {key} mismatch')
        if previous_after is not None and before!=previous_after:
            errors.append(f'{identity}: previous after_sha256 does not match before_sha256')
        if record.get('actor') not in model.ACTORS or not isinstance(record.get('summary'),str) or not isinstance(record.get('ops'),list):
            errors.append(f'{identity}: invalid actor or operation summary')
        previous_hash=digest(raw)
        previous_after=record.get('after_sha256')
        if not isinstance(previous_after,str) or len(previous_after)!=64:
            errors.append(f'{identity}: invalid after_sha256')
    head=digest((folder/'storyboard.json').read_bytes())
    if checked and previous_after!=head:
        errors.append('storyboard.json: head after_sha256 mismatch')
    return dict(id=folder.name,ok=not errors,legacySnapshots=len(legacy),verifiedRevisions=len(checked),
                chainStart=checked[0] if checked else None,lastRevision=checked[-1] if checked else None,
                headSHA256=head,headManifestSHA256=previous_hash,errors=errors)
