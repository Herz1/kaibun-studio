"""把 v11 分镜补丁与快照差异整理为面向导演台的可读变更列表。"""
from functools import lru_cache
import re

import core
from . import model


_BUILTIN_SPEAKERS = {
    'producer': '制作人',
    'president': '社长',
    'narrator': '旁白',
    'believer': '信徒',
    'nurse': '护士',
    'anchor': '主播',
    'mob_male': '路人男',
    'mob_female': '路人女',
    'staff_male': '男工作人员',
    'staff_female': '女工作人员',
    'reporter': '记者',
    'fan_male': '男粉丝',
    'fan_female': '女粉丝',
    'shopkeeper': '店主',
}

_EXACT_LABELS = {
    'sub.ja': '日文台词',
    'sub.zh': '中文字幕',
    'face.expr': '表情',
    'face.cues': '句内演出',
    'act.motion': '身体动作',
    'act.stage[].outfit': '衣装',
    'act.stage[].x': '站位',
    'act.camera': '镜头',
    'set.background': '背景',
    'sfx': '音效',
}

_PREFIX_LABELS = (
    ('face.cues[]', '句内演出'),
    ('act.camera.', '镜头'),
    ('voice.', '语音'),
    ('timing.', '留白'),
    ('style.', '字幕样式'),
    ('music.', '配乐'),
    ('sfx[]', '音效'),
)

_ROOT_LABELS = {
    'voice': '语音',
    'timing': '留白',
    'style': '字幕样式',
    'music': '配乐',
    'sfx': '音效',
}

_INDEX_RE = re.compile(r'\[\d+\]')
_META_KEYS = frozenset({'_src', '_lock', '_why', 'legacy'})


@lru_cache(maxsize=1)
def _speaker_names():
    names = dict(_BUILTIN_SPEAKERS)
    for char in core.characters():
        names[char['id']] = char.get('nameZh') or char.get('name') or char['id']
    return names


def speaker_name(speaker_id):
    if not speaker_id:
        return ''
    return _speaker_names().get(speaker_id, str(speaker_id))


def _format_field_parts(parts):
    """把路径片段格式化为带数组下标的字段名，如 ['act','stage','0','outfit'] -> 'act.stage[0].outfit'。"""
    out = []
    for part in parts:
        text = str(part)
        if text.isascii() and text.isdecimal() and out:
            out[-1] = f'{out[-1]}[{text}]'
        else:
            out.append(text)
    return '.'.join(out)


def field_label(field):
    if not field:
        return ''
    norm = _INDEX_RE.sub('[]', field)
    if norm in _EXACT_LABELS:
        return _EXACT_LABELS[norm]
    if norm in _ROOT_LABELS:
        return _ROOT_LABELS[norm]
    for prefix, label in _PREFIX_LABELS:
        if norm.startswith(prefix):
            return label
    segs = [s for s in field.split('.') if s]
    return '.'.join(segs[-2:]) if len(segs) >= 2 else field


def _truncate(text, limit=60):
    single = ' '.join(str(text).split())
    if len(single) <= limit:
        return single
    return single[:limit - 1] + '…'


def _format_scalar(value):
    if value is None:
        return ''
    if isinstance(value, bool):
        return '是' if value else '否'
    if isinstance(value, float):
        return f'{value:g}'
    return str(value)


def _format_inline(value):
    if value is None:
        return ''
    if isinstance(value, (bool, int, float)):
        return _format_scalar(value)
    if isinstance(value, str):
        return _truncate(value, 24)
    if isinstance(value, list):
        return f'{len(value)}项'
    if isinstance(value, dict):
        keys = [k for k in ('who', 'character', 'outfit', 'x', 'at', 'id', 'type', 'move', 'expr', 'zh', 'note') if k in value]
        if not keys:
            keys = list(value.keys())[:3]
        return ','.join(f'{k}={_format_inline(value[k])}' for k in keys[:3])
    return str(value)


def summarize(value, limit=60):
    if value is None:
        return ''
    if isinstance(value, str):
        return _truncate(value, limit)
    if isinstance(value, (bool, int, float)):
        return _truncate(_format_scalar(value), limit)
    if isinstance(value, list):
        if not value:
            return '0 项'
        items = [_format_inline(item) for item in value[:3]]
        suffix = '、'.join(items) + ('…' if len(value) > 3 else '')
        return _truncate(f'{len(value)} 项：{suffix}', limit)
    if isinstance(value, dict):
        if not value:
            return '{}'
        body = '，'.join(f'{k}={_format_inline(v)}' for k, v in value.items())
        return _truncate(body, limit)
    return _truncate(str(value), limit)


def _kind_for(field, old_val, new_val):
    if field in ('sub.ja', 'sub.zh'):
        return 'text'
    if isinstance(old_val, list) or isinstance(new_val, list):
        return 'list'
    return 'value'


def _make_change(scene_id, scene_title, beat_id, speaker, field, old_val, new_val, *, label=None, kind=None):
    resolved_kind = kind or _kind_for(field, old_val, new_val)
    item = {
        'scene': scene_id,
        'sceneTitle': scene_title or '',
        'beat': beat_id,
        'speaker': speaker,
        'speakerName': speaker_name(speaker),
        'field': field,
        'label': label if label is not None else field_label(field),
        'before': summarize(old_val),
        'after': summarize(new_val),
        'kind': resolved_kind,
    }
    if resolved_kind == 'text':
        item['beforeRaw'] = '' if old_val is None else str(old_val)
        item['afterRaw'] = '' if new_val is None else str(new_val)
    return item


def _stage_actor(entry):
    if not isinstance(entry, dict):
        return None
    return entry.get('who') or entry.get('character')


_OUTFIT_NAMES = None


def _outfit_name(outfit_id):
    """衣装 ID → 中文名（取不到时原样返回）；None 表示沿用默认衣装。"""
    global _OUTFIT_NAMES
    if outfit_id in (None, ''):
        return '默认'
    if _OUTFIT_NAMES is None:
        try:
            import core
            _OUTFIT_NAMES = {o['id']: (o.get('nameZh') or o.get('name') or o['id']) for o in core.catalog()['outfits']}
        except Exception:
            _OUTFIT_NAMES = {}
    return _OUTFIT_NAMES.get(outfit_id, outfit_id)


def _stage_change(scene_id, scene_title, beat_id, actor, idx, sub_key, old_val, new_val):
    if sub_key == 'outfit':
        old_val, new_val = _outfit_name(old_val), _outfit_name(new_val)
    elif sub_key == 'x':
        old_val = '默认' if old_val is None else round(float(old_val), 2)
        new_val = '默认' if new_val is None else round(float(new_val), 2)
    return _make_change(scene_id, scene_title, beat_id, actor, f'act.stage[{idx}].{sub_key}', old_val, new_val)


def _expand_stage_changes(scene_id, scene_title, beat_id, speaker, old_stage, new_stage):
    """当整个 act.stage 数组仅变更了角色的 outfit 或 x 时，拆分为精确的衣装/站位差异。"""
    old_list = old_stage if isinstance(old_stage, list) else []
    new_list = new_stage if isinstance(new_stage, list) else []
    if len(new_list) < len(old_list):
        return None
    old_by_actor = {}
    for entry in old_list:
        actor = _stage_actor(entry)
        if not actor or actor in old_by_actor:
            return None
        old_by_actor[actor] = entry
    seen_new = set()
    expanded = []
    for idx, new_entry in enumerate(new_list):
        actor = _stage_actor(new_entry)
        if not actor or actor in seen_new:
            return None
        seen_new.add(actor)
        old_entry = old_by_actor.get(actor)
        if old_entry is None:
            non_id_keys = set(new_entry.keys()) - {'who', 'character'}
            if not non_id_keys or not non_id_keys <= {'outfit', 'x'}:
                return None
            for sub_key in ('outfit', 'x'):
                if sub_key in new_entry:
                    expanded.append(_stage_change(scene_id, scene_title, beat_id, actor, idx, sub_key, None, new_entry[sub_key]))
        else:
            changed_keys = {k for k in (old_entry.keys() | new_entry.keys()) if old_entry.get(k) != new_entry.get(k)}
            if not changed_keys:
                continue
            if not changed_keys <= {'outfit', 'x'}:
                return None
            for sub_key in ('outfit', 'x'):
                if sub_key in changed_keys:
                    expanded.append(_stage_change(scene_id, scene_title, beat_id, actor, idx, sub_key, old_entry.get(sub_key), new_entry.get(sub_key)))
    if set(old_by_actor) - seen_new:
        return None
    return expanded if expanded else None


def _index_sb(sb):
    scenes = {}
    beats = {}
    for sc in (sb or {}).get('scenes', []):
        scenes[sc['id']] = sc
        for b in sc.get('beats', []):
            beats[(sc['id'], b['id'])] = b
    return scenes, beats


def _locate_from_path(parts, before_scenes, after_scenes, before_beats, after_beats):
    scene_id = None
    scene_title = ''
    beat_id = None
    speaker = None
    field_parts = parts
    if len(parts) >= 2 and parts[0] == 'scenes':
        scene_id = parts[1]
        sc = after_scenes.get(scene_id) or before_scenes.get(scene_id) or {}
        scene_title = sc.get('title', '')
        if len(parts) >= 4 and parts[2] == 'beats':
            beat_id = parts[3]
            b = after_beats.get((scene_id, beat_id)) or before_beats.get((scene_id, beat_id)) or {}
            speaker = b.get('speaker')
            field_parts = parts[4:]
        else:
            field_parts = parts[2:]
    return scene_id, scene_title, beat_id, speaker, field_parts


def _describe_op(op, before_sb, after_sb, before_scenes, after_scenes, before_beats, after_beats):
    kind = op.get('op')
    if kind in ('set', 'unset', 'lock', 'unlock'):
        path = op.get('path', '')
        parts = path.split('/') if path else []
        scene_id, scene_title, beat_id, speaker, field_parts = _locate_from_path(
            parts, before_scenes, after_scenes, before_beats, after_beats,
        )
        field = _format_field_parts(field_parts) if field_parts else '*'
        if kind in ('lock', 'unlock'):
            base_label = '整项' if field == '*' else field_label(field)
            suffix = '（锁定）' if kind == 'lock' else '（解锁）'
            before_val = '未锁定' if kind == 'lock' else '已锁定'
            after_val = '已锁定' if kind == 'lock' else '未锁定'
            return [_make_change(
                scene_id, scene_title, beat_id, speaker, field,
                before_val, after_val, label=base_label + suffix, kind='value',
            )]
        old_val = op.get('old')
        if kind == 'unset':
            new_val = None
        elif 'value' in op:
            new_val = op['value']
        else:
            new_val = _read_path(after_sb, parts)
        if field == 'act.stage':
            expanded = _expand_stage_changes(scene_id, scene_title, beat_id, speaker, old_val, new_val)
            if expanded is not None:
                return expanded
        stage_field = re.fullmatch(r'act\.stage\[(\d+)\]\.(outfit|x)', field)
        if stage_field:
            idx, sub_key = int(stage_field.group(1)), stage_field.group(2)
            beat = after_beats.get((scene_id, beat_id)) or before_beats.get((scene_id, beat_id)) or {}
            stage = ((beat.get('act') or {}).get('stage') or [])
            actor = _stage_actor(stage[idx]) if idx < len(stage) else None
            return [_stage_change(scene_id, scene_title, beat_id, actor or speaker, idx, sub_key, old_val, new_val)]
        return [_make_change(scene_id, scene_title, beat_id, speaker, field, old_val, new_val)]

    if kind == 'insert_beat':
        sid = op.get('scene')
        bid = op.get('id')
        sc = after_scenes.get(sid) or before_scenes.get(sid) or {}
        b = after_beats.get((sid, bid)) or op.get('value') or {}
        text = b.get('sub', {}).get('zh') or b.get('sub', {}).get('ja') or ''
        return [_make_change(
            sid, sc.get('title', ''), bid, b.get('speaker'),
            'beats', '', text, label='新增台词', kind='text',
        )]

    if kind == 'delete_beat':
        sid = op.get('scene')
        bid = op.get('beat') or op.get('id')
        sc = before_scenes.get(sid) or after_scenes.get(sid) or {}
        b = before_beats.get((sid, bid)) or {}
        text = b.get('sub', {}).get('zh') or b.get('sub', {}).get('ja') or ''
        return [_make_change(
            sid, sc.get('title', ''), bid, b.get('speaker'),
            'beats', text, '', label='删除台词', kind='text',
        )]

    if kind == 'move_beat':
        sid = op.get('scene')
        to_sid = op.get('toScene', sid)
        bid = op.get('beat') or op.get('id')
        sc = after_scenes.get(to_sid) or before_scenes.get(sid) or {}
        b = after_beats.get((to_sid, bid)) or before_beats.get((sid, bid)) or {}
        return [_make_change(
            to_sid, sc.get('title', ''), bid, b.get('speaker'),
            'beats', sid, to_sid, label='移动台词', kind='value',
        )]

    if kind == 'insert_scene':
        sid = op.get('id')
        sc = after_scenes.get(sid) or op.get('value') or {}
        return [_make_change(
            sid, sc.get('title', ''), None, None,
            'scenes', '', sc.get('title', sid), label='新增场景', kind='value',
        )]

    if kind == 'delete_scene':
        sid = op.get('scene') or op.get('id')
        sc = before_scenes.get(sid) or {}
        return [_make_change(
            sid, sc.get('title', ''), None, None,
            'scenes', sc.get('title', sid), '', label='删除场景', kind='value',
        )]

    return []


def _read_path(sb, parts):
    if not sb or not parts:
        return None
    try:
        owner_obj, keys = model.owner(sb, '/'.join(parts))[-1]
        return model.get(owner_obj, keys)
    except ValueError:
        return None


def _diff_objects(old_obj, new_obj, prefix, scene_id, scene_title, beat_id, speaker, out):
    old_map = old_obj if isinstance(old_obj, dict) else {}
    new_map = new_obj if isinstance(new_obj, dict) else {}
    for key in dict.fromkeys([*old_map.keys(), *new_map.keys()]):
        if key in _META_KEYS or key in ('id', 'beats', 'scenes'):
            continue
        old_val = old_map.get(key)
        new_val = new_map.get(key)
        if old_val == new_val:
            continue
        field = f'{prefix}.{key}' if prefix else key
        if field == 'act.stage':
            expanded = _expand_stage_changes(scene_id, scene_title, beat_id, speaker, old_val, new_val)
            if expanded is not None:
                out.extend(expanded)
                continue
        if isinstance(old_val, dict) and isinstance(new_val, dict) and field not in ('act.camera', 'set.card', 'set.transitionIn'):
            _diff_objects(old_val, new_val, field, scene_id, scene_title, beat_id, speaker, out)
        else:
            out.append(_make_change(scene_id, scene_title, beat_id, speaker, field, old_val, new_val))


def _diff_storyboards(before_sb, after_sb):
    out = []
    if before_sb == after_sb:
        return out
    _diff_objects(before_sb, after_sb, '', None, '', None, None, out)
    before_scenes = {s['id']: s for s in (before_sb or {}).get('scenes', [])}
    after_scenes = {s['id']: s for s in (after_sb or {}).get('scenes', [])}
    for sid in dict.fromkeys([*before_scenes.keys(), *after_scenes.keys()]):
        old_sc = before_scenes.get(sid)
        new_sc = after_scenes.get(sid)
        if old_sc is None:
            out.append(_make_change(sid, new_sc.get('title', ''), None, None, 'scenes', '', new_sc.get('title', sid), label='新增场景', kind='value'))
            continue
        if new_sc is None:
            out.append(_make_change(sid, old_sc.get('title', ''), None, None, 'scenes', old_sc.get('title', sid), '', label='删除场景', kind='value'))
            continue
        if old_sc == new_sc:
            continue
        sc_title = new_sc.get('title', old_sc.get('title', ''))
        _diff_objects(old_sc, new_sc, '', sid, sc_title, None, None, out)
        old_beats = {b['id']: b for b in old_sc.get('beats', [])}
        new_beats = {b['id']: b for b in new_sc.get('beats', [])}
        for bid in dict.fromkeys([*old_beats.keys(), *new_beats.keys()]):
            old_b = old_beats.get(bid)
            new_b = new_beats.get(bid)
            if old_b is None:
                text = new_b.get('sub', {}).get('zh') or new_b.get('sub', {}).get('ja') or ''
                out.append(_make_change(sid, sc_title, bid, new_b.get('speaker'), 'beats', '', text, label='新增台词', kind='text'))
                continue
            if new_b is None:
                text = old_b.get('sub', {}).get('zh') or old_b.get('sub', {}).get('ja') or ''
                out.append(_make_change(sid, sc_title, bid, old_b.get('speaker'), 'beats', text, '', label='删除台词', kind='text'))
                continue
            if old_b == new_b:
                continue
            _diff_objects(old_b, new_b, '', sid, sc_title, bid, new_b.get('speaker') or old_b.get('speaker'), out)
    return out


def describe(before_sb, after_sb, applied=None):
    """生成可读差异列表：有 applied 时按补丁操作整理，否则直接比对前后分镜。"""
    if applied:
        before_scenes, before_beats = _index_sb(before_sb)
        after_scenes, after_beats = _index_sb(after_sb)
        changes = []
        for op in applied:
            changes.extend(_describe_op(
                op, before_sb, after_sb, before_scenes, after_scenes, before_beats, after_beats,
            ))
        return changes
    return _diff_storyboards(before_sb, after_sb)
