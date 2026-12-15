"""Feedback loop for the opt-in auto Fish variant. Legacy loops stay intact."""
from __future__ import annotations

import json
import re

import core
import emotion_tags as tags
from speech_text import spoken_body


def best_auto_take(takes):
    """Audit is the gate. Fit only ranks clean takes of this same utterance."""
    clean = [t for t in takes if t.get('audit', {}).get('passed')]
    if clean:
        return max(clean, key=lambda t: (t.get('fit') or {}).get('score', .5))
    return min(takes, key=lambda t: (len(t['audit'].get('issues') or []),
                                    'text-mismatch' in t['audit'].get('issues', []),
                                    'vocal-sound' in t['audit'].get('issues', []),
                                    -(t.get('fit') or {}).get('score', .5)))


def attempt_record(take):
    """Keep a full nested audit and stable, directly readable attempt fields."""
    record = {k: v for k, v in take.items() if k != 'attempts'}
    audit = record.get('audit') or {}
    record.update(issues=list(audit.get('issues') or []), passed=audit.get('passed'))
    return record


def emotional_alternative(takes):
    eligible = [t for t in takes if t.get('tagRung') in (0, 1, 2) and tags.tags_in(t.get('request', ''))
                and (t.get('audit') or {}).get('passed') is False]
    if not eligible:
        return None
    best = min(eligible, key=lambda t: (len((t.get('audit') or {}).get('issues') or []),
                                        -(t.get('fit') or {}).get('score', .5)))
    return {**attempt_record(best), 'chosen': False, 'emotionAlternative': True,
            'note': '带情绪但自检未过：原因 ' + '、'.join((best.get('audit') or {}).get('issues') or ['未通过'])}


def annotate_dropped(takes, base):
    failed = any(tags.tags_in(t.get('request', '')) and (t.get('audit') or {}).get('passed') is False for t in takes)
    for take in takes:
        take['emotionDropped'] = bool(tags.tags_in(base) and failed and take.get('tagRung') == 3
                                      and (take.get('audit') or {}).get('passed') and not tags.tags_in(take.get('request', '')))
    if any(t['emotionDropped'] for t in takes):
        alternative = emotional_alternative(takes)
        if alternative:
            for take in takes:
                if take.get('file') == alternative.get('file'):
                    take.update(emotionAlternative=True, note=alternative['note'])
    return takes


def preserve_emotional_candidate(project, selected, takes):
    """Sidecar only: failed emotional audio stays available for human audition."""
    if not tags.emotion_dropped(selected):
        return None
    candidate = emotional_alternative(takes)
    if candidate is None:
        return None
    import review
    with review.LOCK:
        path = review._folder(project) / 'candidates.json'
        candidates = core.read_json(path, {})
        rows = candidates.setdefault(selected['id'], [])
        if any(t.get('file') == candidate.get('file') for t in rows):
            return candidate
        candidate['at'] = review._now()
        rows.append(candidate)
        core.atomic_json(path, candidates)
        review._record(project, 'emotion-candidate', 'check', selected['id'],
                       after={'file': candidate.get('file'), 'tagRung': candidate.get('tagRung')}, note=candidate['note'])
    return candidate


def auto_info(line, scene=None, project=None):
    import fish_v10 as fish
    base = fish.spoken_text({**line, '_emotionScene': scene, '_emotionProject': project}, 'auto')
    families = tags.text_families(base)
    family = line.get('fishFamily') or next((f for f in families if f != 'neutral'), families[0])
    if family not in tags.FAMILIES:
        family = 'neutral'
    return base, family, 'ai' if line.get('fishText') else 'rule'


def longer_ellipsis_pauses(request, line):
    # QA reports a pause list, not which written ellipsis failed. Widen only
    # original ellipsis positions, never comma pauses. Retain the choice through
    # emotion rungs; a future QA with locations can narrow these replacements.
    expected = spoken_body(line['text'], 'break')
    offsets = {len(tags._visible(tags.TAG.sub('', expected[:m.start()]))) for m in tags.TAG.finditer(expected)}
    return tags.TAG.sub(lambda m: '[long pause]' if m[1].lower() == 'break' and
                        len(tags._visible(tags.TAG.sub('', request[:m.start()]))) in offsets else m[0], request)


def auto_takes(line, speed=.9, takes=3, start=0, previous=(), scene=None, project=None):
    """Stop at the first clean new take; rank any clean historical candidates.

    Full requests and audits, including failures, are retained for the next AI
    prompt and reliability update. No prefetch of a rung that feedback may change.
    """
    import fish_v10 as fish
    if type(takes) is not int or not 1 <= takes <= 10:
        raise ValueError('takes 必须为 1–10')
    base, family, by = auto_info(line, scene, project)
    tried = [attempt_record(t) for t in previous]
    baseline = tags.speaker_baseline(line.get('voiceCharacter') or line['speaker'])
    for take in tried:
        if 'fit' not in take:
            take['fit'] = tags.acoustic_fit(take, family, baseline)
    if any(t.get('audit', {}).get('passed') for t in tried):
        return annotate_dropped(tried, base)
    position, longer = 0, False
    if tried:
        prior = tried[-1]
        position = tags.TAG_RUNGS.index(prior.get('tagRung', 0))
        issues = (prior.get('audit') or {}).get('issues') or []
        if set(issues) & {'vocal-sound', 'text-mismatch'}:
            position = min(len(tags.TAG_RUNGS) - 1, position + 1)
        longer = 'ellipsis-without-pause' in issues or '[long pause]' in prior.get('request', '')
    # Layout whitespace is not a different emotional request. A skipped rung
    # consumes no take number or request budget, including on a resumed run.
    request_key = lambda request: re.sub(r'\s+', '', request)
    seen = {request_key(t['request']) for t in tried if isinstance(t.get('request'), str)}
    generated = 0
    while generated < takes and position < len(tags.TAG_RUNGS):
        rung = tags.TAG_RUNGS[position]
        request = tags.degrade(base, rung, family)
        if longer:
            request = longer_ellipsis_pauses(request, line)
        key = request_key(request)
        if key in seen:
            position += 1
            continue
        seen.add(key)
        n = start + generated
        take = fish.take({**line, '_autoRequest': request}, 'auto', speed, n)
        take.update(tagRung=rung, family=family, tagsBy=by, baseFishText=base, tagsVersion=tags.VERSION,
                    fishText=line.get('fishText'), voiceStyle=line.get('voiceStyle', 'auto'))
        take['audit'] = fish.audit_take(take)
        take['fit'] = tags.acoustic_fit(take, family, baseline)
        tags.record_audit(take)
        tried.append(attempt_record(take))
        generated += 1
        if take['audit']['passed']:
            break
        issues = set(take['audit'].get('issues') or [])
        if issues & {'vocal-sound', 'text-mismatch'}:
            position += 1
        if 'ellipsis-without-pause' in issues:
            longer = True
    return annotate_dropped(tried, base)


def auto_produce(args, retry_only=False):
    """Write take/candidate sidecars; never mutate project JSON."""
    import fish_v10 as fish
    fish.OUT.mkdir(exist_ok=True)
    path = fish.OUT / f'{args.project}-auto-final.json'
    done = core.read_json(path, {})
    project = core.read_json(fish.PROJECTS / f'{args.project}.json')
    selected = []
    for scene in project['scenes']:
        for line in scene['lines']:
            if not line.get('text') or line.get('lockedAudio'):
                continue
            if args.speakers and line['speaker'] not in args.speakers:
                continue
            if getattr(args, 'lines', None) and line['id'] not in args.lines:
                continue
            selected.append((scene, line))
    if getattr(args, 'lines', None) and set(args.lines) - {l['id'] for _, l in selected}:
        raise ValueError('有台词 ID 不存在、被锁定或不属于所选角色')
    tags.tag_stats()
    for scene, line in selected:
        base, _, _ = auto_info(line, scene, project)
        prior, tried = done.get(line['id']), []
        matching = (prior and prior.get('text') == line['text'] and prior.get('baseFishText') == base and
                    prior.get('speed') == args.speed and prior.get('tagsVersion') == tags.VERSION)
        if matching:
            if prior.get('audit', {}).get('passed') and prior['audit'].get('version') == fish.AUDIT_VERSION:
                continue
            if retry_only or prior.get('audit', {}).get('version') != fish.AUDIT_VERSION:
                prior['audit'] = fish.audit_take(prior)
            tried = [*prior.get('attempts', [])]
            chosen = {k: v for k, v in prior.items() if k != 'attempts'}
            if not any(t.get('file') == prior.get('file') for t in tried):
                tried.append(chosen)
            else:
                tried = [chosen if t.get('file') == prior.get('file') else t for t in tried]
            tried = [t for t in tried if t.get('audit', {}).get('version') == fish.AUDIT_VERSION]
        elif retry_only and not prior:
            continue
        start = max((t.get('take', -1) for t in tried), default=-1) + 1
        tried = auto_takes(line, args.speed, args.takes, start, tried, scene, project)
        best = dict(best_auto_take(tried))
        best['attempts'] = [attempt_record(t) for t in tried]
        done[line['id']] = best
        core.atomic_json(path, done)
        preserve_emotional_candidate(args.project, best, tried)
        print('OK  ' if best['audit']['passed'] else 'FLAG', line['speaker'], line['id'],
              'rung', best['tagRung'], 'fit', best['fit']['score'],
              'emotionDropped', best['emotionDropped'], best['audit']['issues'], flush=True)
    tags.tag_stats()
    rows = list(done.values())
    summary = {'lines': len(rows), 'clean': sum(t['audit']['passed'] for t in rows),
               'flagged': {t['id']: t['audit']['issues'] for t in rows if not t['audit']['passed']}}
    core.atomic_json(fish.OUT / f'{args.project}-auto-final-audit.json', summary)
    print('SUMMARY', json.dumps(summary, ensure_ascii=False), flush=True)
    return summary
