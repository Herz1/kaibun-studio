"""Review/CLI adapters for emotion cues; no synthesis or browser operations."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import core
import emotion_tags as tags
import review
from character_dictionary import CHARACTER_SCRIPT_DICT
from delivery_director import MANNER


def selected_takes(project):
    """Resolve the selected audio, never an unchosen last candidate.

    Unassembled auto projects have no fishTake. Assembled fishTake dictionaries
    may omit metadata; enrich them only from a matching source take/attempt.
    """
    identity = project.get('id')
    if not identity:
        return {l['id']: l.get('fishTake') or {} for s in project['scenes'] for l in s['lines']}
    source = core.safe_id(project.get('revisionOf') or identity)
    recorded = core.read_json(core.WORK / 'fish-v10' / (source + '-auto-final.json'), {})
    candidates = core.read_json(review._folder(identity) / 'candidates.json', {})
    result = {}

    def matches(actual, candidate):
        # Request and take number together identify old compact fishTake rows.
        return (bool(actual.get('request')) and actual.get('request') == candidate.get('request')
                and all(actual.get(k) is None or candidate.get(k) is None or actual[k] == candidate[k]
                        for k in ('file', 'take', 'variant', 'speed')))

    for scene in project['scenes']:
        for line in scene['lines']:
            lid = line['id']
            actual = line.get('fishTake') or {}
            cached = recorded.get(lid) or {}
            if cached.get('text', line.get('text')) != line.get('text'):
                cached = {}
            if not actual:
                result[lid] = cached
                continue
            choices = [cached, *reversed(cached.get('attempts', [])),
                       *(t for t in candidates.get(lid, []) if t.get('chosen'))]
            metadata = next((t for t in choices if matches(actual, t)), {})
            result[lid] = {**metadata, **{k: v for k, v in actual.items() if v is not None}}
    return result


def dropped_feedback(take):
    original = take.get('baseFishText') or next((t.get('request') for t in take.get('attempts', [])
                                                if tags.tags_in(t.get('request', ''))), '')
    failures = [{'rung': t.get('tagRung'), 'tags': tags.tags_in(t.get('request', '')),
                 'issues': (t.get('audit') or {}).get('issues', t.get('issues'))}
                for t in take.get('attempts', []) if (t.get('audit') or {}).get('passed', t.get('passed')) is False]
    return {'emotionDropped': True, 'passedRung': take.get('tagRung'), 'originalTags': tags.tags_in(original),
            'failures': failures, 'advice': '某标签连续不过、最后无标签才过；换一种不易出杂音的写法，保留情绪意图，避免照搬失败标签。'}


def emotion(project, scene=None, line=None):
    p = review._load(project)
    if scene is not None and not 0 <= scene < len(p['scenes']):
        raise ValueError('场序超出范围')
    rows = []
    selected = selected_takes(p)
    for si, s in enumerate(p['scenes']):
        if scene is not None and scene != si:
            continue
        for item in s['lines']:
            if line and item['id'] != line:
                continue
            if not item.get('text') or item.get('lockedAudio'):
                continue
            rule = tags.rule_tags(item, s, p)
            text = item.get('fishText') or rule['fishText']
            latest = selected.get(item['id']) or {}
            rows.append({'id': item['id'], 'scene': si, 'speaker': item.get('speaker'),
                         'by': 'ai' if item.get('fishText') else 'rule', 'author': item.get('fishTextBy'),
                         'families': [item['fishFamily']] if item.get('fishFamily') else tags.text_families(text),
                         'tags': tags.tags_in(text), 'fishText': text,
                          'tagRung': latest.get('tagRung'), 'fit': latest.get('fit'),
                          'emotionDropped': tags.emotion_dropped(latest), 'selectedRequest': latest.get('request'),
                         'rule': rule['sentences']})
    if line and not rows:
        raise ValueError('找不到可配音的台词：' + line)
    return {'project': project, 'lines': rows}


def guide(stats=None):
    stats = tags.reliability() if stats is None else stats
    lines = [
        '任务：逐句导演 Fish 英文情感标签；台词与字幕不可修改。',
        '严格输出 JSON 数组 [{"id":"…","fishText":"…","family":"…","why":"中文导演理由"}]，不要代码围栏。',
        'family 使用下列族；多情绪时填主族，并在 why 说明句内转折。标签在它修饰的词语之前。',
        '按 。！？…… 分句，每句 ≤2 个、每条台词 ≤8 个情感标签，相邻同情绪不重复。停顿不计入情感额度。',
        '标签只能是 ASCII 英文，每个 ≤40 字符。去掉标签后，内容须与规范读音版台词逐字相同（包括标点，忽略空白）。',
        '下列规则参考的 fishText 已做读音与省略号规范化，可直接保留其正文。不可同义改写、漏字或添加拟声。',
        '[break]/[long pause] 只可放原文「……」或「、」处；保留「、」。句首/尾省略号按规范移除，绝不原样送进模型。',
        '哭腔/抽泣标签容易带出台本外无字发声，优先 tearful/voice trembling；台本没有的哭声不因标签获得许可。',
        '声学阈值会误判 30–65% 的原作声优片段；fit 与 emotion-mismatch 仅供排序/听审，不能作通过门槛。',
        '实测是同录次的关联通过率，不是标签导致失败的因果判断；样本 <5 不下结论。推荐顺序随可靠性表更新。',
    ]
    for family, data in tags.FAMILIES.items():
        descriptions = []
        for cue in tags.recommended(family, stats):
            row = stats.get('tags', {}).get(cue, {})
            n = row.get('uses', 0)
            rate = f"{row['passRate']:.0%}" if n else '未测'
            descriptions.append(f'{cue} ({n}次/{rate}' + ('，不足5' if n < 5 else '') + ')')
        lines.append(f"- {family}: {' / '.join(descriptions)}；方向={json.dumps(data['directions'], ensure_ascii=False)}")
    for cue, row in stats.get('tags', {}).items():
        if row.get('blacklisted'):
            lines.append(f"- 黑名单 [{cue}] {row['uses']}次/{row['passRate']:.0%}；替代={', '.join(tags.recommended(row['family'], stats)[:2])}")
    return lines


def emotion_pack(project, scene=None, only_flagged=False):
    p = review._load(project)
    selected = selected_takes(p)
    view = review.table(project)
    flagged = review.flagged_ids(view['lines'], view['findings'])
    flagged.update(lid for lid, take in selected.items() if tags.emotion_dropped(take))
    marked = {r['id']: r.get('mark') for r in view['lines']}
    for lid, mark in marked.items():
        if mark and mark['verdict'] in ('redo', 'rewrite', 'hold'):
            flagged.add(lid)
    if scene is not None and not 0 <= scene < len(p['scenes']):
        raise ValueError('场序超出范围')
    stats = tags.tag_stats()
    history = tags.audited_records(stats)
    candidates = core.read_json(review._folder(project) / 'candidates.json', {})
    lines = [f'# 情感标签提示包 · {project}', '', *guide(stats), '',
             '保存输出为与本包同名的 .json；保留同名 .context.json。应用时读取其中的目标工程和原始字段，避免误写另一个版本。',
             '验证：gws.py emotion-apply <同名.json> --dry-run；按 rejected 文件修正后再执行不带 --dry-run 的命令。']
    context = {'project': project, 'lines': {}}
    for si, s in enumerate(p['scenes']):
        if scene is not None and si != scene:
            continue
        entries = [(i, item) for i, item in enumerate(s['lines']) if item.get('text') and
                   not item.get('lockedAudio') and (not only_flagged or item['id'] in flagged)]
        lines += ['', f"## 场 {si} · {s.get('name', s['id'])}",
                  '立绘状态 ' + json.dumps(s.get('cast', []), ensure_ascii=False, separators=(',', ':'))]
        for i, item in entries:
            lid = item['id']
            speaker = item.get('voiceCharacter') or item.get('speaker')
            rule = tags.rule_tags(item, s, p)
            context['lines'][lid] = {key: copy.deepcopy(item.get(key)) for key in ('text', 'fishText')}
            previous = s['lines'][i - 1].get('text') if i else None
            following = s['lines'][i + 1].get('text') if i + 1 < len(s['lines']) else None
            feedback = [t for t in history if t.get('id') == lid]
            feedback += candidates.get(lid, [])
            if item.get('fishTake'):
                feedback.append(item['fishTake'])
            take = selected.get(lid) or {}
            feedback += [*take.get('attempts', []), *([take] if take else [])]
            feedback = list({t.get('file') or tags._signature(t): t for t in feedback}.values())
            brief = [{'tags': tags.tags_in(t.get('request', '')), 'rung': t.get('tagRung'),
                      'issues': (t.get('audit') or {}).get('issues'), 'passed': (t.get('audit') or {}).get('passed'),
                      'fit': t.get('fit')} for t in feedback]
            context_line = {'phase': item.get('phase', item.get('sourcePhase')),
                            'deliveryContext': item.get('deliveryContext'), 'voiceStyle': item.get('voiceStyle'),
                            'motion': item.get('motion'), 'face': item.get('face'), 'eye': item.get('eyeDirection'),
                            'previous': previous, 'next': following, 'zh': item.get('translation')}
            feedback_summary = {'takes': brief, 'mark': marked.get(lid)}
            if tags.emotion_dropped(take):
                feedback_summary['emotionDropped'] = dropped_feedback(take)
            lines += [f"### {lid} · {speaker}",
                      '原文 ' + item['text'],
                      '说话方式 ' + MANNER.get(speaker, '') + ' ' + CHARACTER_SCRIPT_DICT.get(speaker, {}).get('speechTraits', ''),
                      '上下文 ' + json.dumps(context_line, ensure_ascii=False, separators=(',', ':')),
                      '规则参考 ' + json.dumps(rule, ensure_ascii=False, separators=(',', ':')),
                      '反馈 ' + json.dumps(feedback_summary, ensure_ascii=False, separators=(',', ':'))]
    return '\n'.join(lines) + '\n', context


def write_pack(project, scene, only_flagged, output):
    path = core.contained(core.ROOT, Path(output).resolve())
    text, context = emotion_pack(project, scene, only_flagged)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, 'utf-8')
    core.atomic_json(path.with_suffix('.context.json'), context)
    return {'file': str(path), 'context': str(path.with_suffix('.context.json')), 'lines': len(text.splitlines())}


def emotion_apply(document, project, dry_run=False, by='codex', context=None):
    """Validate all rows first, apply accepted rows in ONE primary revision.

    The existing mutation layer provides source sync, optimistic concurrency,
    source snapshots and rollback. A rejected row never mutates either project.
    """
    review._by(by)
    if not isinstance(document, list):
        raise ValueError('输入必须为 [{id,fishText,family,why}] JSON 数组')

    def edit(p, source):
        if p.get('revisionOf') and p['revisionOf'] != project and source is None:
            raise FileNotFoundError('找不到来源工程，不能只写成片标签：' + p['revisionOf'])
        accepted, rejected, changes, source_changes = [], [], [], []
        duplicates = {item.get('id') for item in document if isinstance(item, dict) and isinstance(item.get('id'), str)
                      and sum(isinstance(x, dict) and x.get('id') == item.get('id') for x in document) > 1}
        for entry in document:
            lid = entry.get('id') if isinstance(entry, dict) else None
            issues = []
            item = original = None
            try:
                if not isinstance(lid, str):
                    raise ValueError('每条必须有字符串 id')
                si, _, item = review._locate(p, lid)
                if source:
                    ssi, _, original = review._locate(source, lid)
                if item.get('lockedAudio'):
                    raise ValueError('锁定录音不能写情感标签')
            except ValueError as exc:
                issues.append({'code': 'line-invalid', 'position': 0, 'suggestion': str(exc)})
            if isinstance(lid, str) and lid in duplicates:
                issues.append({'code': 'duplicate-id', 'position': 0, 'suggestion': '每条台词只保留一个输出条目。'})
            if item is not None:
                issues += tags.validate_fish_text(item, entry.get('fishText'))
                if original is not None:
                    issues += tags.validate_fish_text(original, entry.get('fishText'))
                if not isinstance(entry.get('family'), str) or entry['family'] not in tags.FAMILIES:
                    issues.append({'code': 'family-invalid', 'position': 0, 'suggestion': 'family 取标签指南列出的族。'})
                if not isinstance(entry.get('why'), str) or not entry['why'].strip() or len(entry['why']) > 2000:
                    issues.append({'code': 'why-required', 'position': 0, 'suggestion': 'why 填 1–2000 字的导演理由。'})
                if context is not None:
                    expected = context.get('lines', {}).get(lid)
                    # A second AI round may replay already accepted rows from
                    # this pack. Identical submitted tags are an idempotent
                    # replay, while a different intervening edit is a conflict.
                    if (expected is None or item.get('text') != expected.get('text') or
                            item.get('fishText') not in (expected.get('fishText'), entry.get('fishText'))):
                        issues.append({'code': 'emotion-conflict', 'position': 0, 'suggestion': '台词或标签已被别人修改，重新生成提示包。'})
            if issues:
                rejected.append({'id': lid, 'fishText': entry.get('fishText') if isinstance(entry, dict) else None, 'issues': issues})
                continue
            accepted.append(lid)
            values = {'fishText': entry['fishText'], 'fishFamily': entry['family'],
                      'fishTextBy': by, 'fishTextWhy': entry['why']}
            delta, _ = review._edit_line(item, values, si, replan=False)
            changes += delta
            if source:
                source_changes += review._edit_line(original, values, ssi, replan=False)[0]
        return changes, {'accepted': accepted, 'rejected': rejected, '_sourceChanges': source_changes}

    if dry_run:
        p = review._load(project)
        source = review._load(p['revisionOf']) if p.get('revisionOf') and p['revisionOf'] != project else None
        changes, extra = edit(p, source)
        source_changes = extra.pop('_sourceChanges')
        return {'project': project, 'dryRun': True, 'changes': changes, 'sourceChanges': source_changes, 'revision': None, **extra}
    value = review._mutate(project, edit, by=by, action='emotion-apply', note='批量应用情感标签')
    return {key: val for key, val in value.items() if key != 'project'} | {'project': project, 'dryRun': False}


def apply_file(file, dry_run=False, by='codex', project=None):
    path = Path(file).resolve()
    context = core.read_json(path.with_suffix('.context.json'))
    if project and context and context.get('project') != project:
        raise ValueError('--project 与提示包 context 的工程不同')
    project = project or (context or {}).get('project')
    if not project:
        raise ValueError('缺少目标工程：保留提示包同名 .context.json，或显式指定 --project <成片工程>')
    rejected_path = core.contained(core.ROOT, path.with_name(path.stem + '-rejected.json'))
    result = emotion_apply(core.read_json(path), project, dry_run, by, context)
    core.atomic_json(rejected_path, {'project': project, 'dryRun': dry_run, 'rejected': result['rejected']})
    result['rejectedFile'] = str(rejected_path)
    return result


FAR_PAIRS = {frozenset(pair) for pair in [('happy', 'sad'), ('happy', 'angry'), ('happy', 'worried'),
                                          ('relieved', 'angry'), ('relieved', 'worried'),
                                          ('teasing', 'pleading'), ('teasing', 'crying'), ('whisper', 'angry')]}


def check_emotions(project, finding):
    selected = selected_takes(project)
    for si, scene in enumerate(project['scenes']):
        sequence = []
        for line in scene['lines']:
            if not line.get('text') or line.get('lockedAudio'):
                continue
            rule = tags.rule_tags(line, scene, project)
            fish_text = line.get('fishText')
            if fish_text is not None:
                issues = tags.validate_fish_text(line, fish_text)
                for issue in issues:
                    severity = 'warn' if issue['code'] == 'blacklisted-tag' else 'error'
                    finding('blacklisted-tag' if severity == 'warn' else 'fish-text-invalid',
                            issue['code'] + ': ' + issue['suggestion'], severity, line['id'], si)
                ai_families = tags.text_families(fish_text)
                rule_families = {s['family'] for s in rule['sentences']}
                if not line.get('fishTextWhy') and ai_families and not rule_families.intersection(ai_families) and any(
                        frozenset((a, b)) in FAR_PAIRS for a in ai_families for b in rule_families):
                    finding('emotion-disagreement', 'AI 与规则情绪族差异较大且无 why：' + ','.join(ai_families) + ' / ' + ','.join(sorted(rule_families)), 'info', line['id'], si)
                sequence.extend(ai_families)
            else:
                sequence.extend(s['family'] for s in rule['sentences'])
            take = selected.get(line['id']) or {}
            if tags.emotion_dropped(take):
                feedback = dropped_feedback(take)
                finding('emotion-dropped', '第 ' + str(take.get('tagRung')) + ' 档（无情感标签）通过；原标签：' +
                        ', '.join('[' + t + ']' for t in feedback['originalTags']) +
                        '；带情绪录音连续未过，请听候选并改写标签。', 'warn', line['id'], si)
            for note in (take.get('fit') or {}).get('notes', []):
                if isinstance(note, dict) and note.get('code') == 'emotion-mismatch':
                    finding('emotion-mismatch', note.get('message', '情绪声学方向不符，请听审'), 'info', line['id'], si)
            # An old selected recording can contain blacklisted cues even when
            # the current rule recommendation has already moved away from them.
            for cue in set(tags.tags_in(take.get('request', ''))):
                if tags.reliability().get('tags', {}).get(cue, {}).get('blacklisted') and cue not in tags.tags_in(fish_text or ''):
                    finding('blacklisted-tag', '[' + cue + '] 的实测通过率低于50%（≥8条）；建议 ' + ','.join(tags.recommended(tags.family_of(cue))[:2]), 'warn', line['id'], si)
        compact = [f for i, f in enumerate(sequence) if not i or f != sequence[i - 1]]
        reversals = sum(a == c and a != b for a, b, c in zip(compact, compact[1:], compact[2:]))
        if reversals >= 3:
            finding('emotion-oscillation', f'相邻句情绪族来回跳变 {reversals} 次，请核对剧情转折', 'info', scene=si)


def stats_text(stats):
    lines = [f"{stats['takes']} unique takes · unattributed attempts {stats['unattributedAttempts']}（不计入通过率）"]
    for family in [*tags.FAMILIES, 'unknown']:
        rows = [(tag, row) for tag, row in stats['tags'].items() if row['family'] == family]
        if not rows:
            continue
        total = stats['families'].get(family, {})
        lines.append(f"{family} · {total.get('uses', 0)}次 · {total.get('passRate', 0):.1%}")
        for cue, row in sorted(rows, key=lambda item: (item[1]['passRate'], -item[1]['uses'], item[0])):
            lines.append(f"  [{cue}] {row['passed']}/{row['uses']} {row['passRate']:.1%}" +
                         (' BLACKLIST' if row['blacklisted'] else ' 样本<5，不下结论' if not row['conclusive'] else '') +
                         ' issues=' + json.dumps(row['issues'], ensure_ascii=False, sort_keys=True))
    return '\n'.join(lines)
