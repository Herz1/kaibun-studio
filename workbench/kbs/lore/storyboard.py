"""Adapt SB 1.0 dialogue and explicit lore facts to the 283 checker."""
import re

from . import guard


VOCATIVE = re.compile(r'(?:^|[。！？!?\n…])\s*[「『（(]*([^、，,。！？!?…\s]+)(?=[、，,。！？!?…」』]|$)')
HONORIFIC = re.compile(r'(?:ちゃん|さん|さま|くん|君|様|先輩|先生|殿|氏)$')
NON_TARGETS = {'self','camera','audience','everyone','group','auto','none'}


def scene_context(scene,brief):
    canon = brief.get('creativeBrief',{}).get('canon',{})
    lore = scene.get('lore',{})
    return {
        'scene_id':scene['id'],
        'continuity':canon.get('continuity','enza_game_main'),
        'phase':canon.get('phase'),
        'writer_spoiler_tier':canon.get('spoiler_tier',1),
        'alternate_universe_overrides':[item['fact'] for item in canon.get('au_changes',[])],
        **lore,
        'knowledge':{item['character_id']:item for item in lore.get('knowledge',[])},
    }


def target_forms(db,speaker,target):
    names = db['roles'][target]['name_ja'].split()
    known = db['calls'].get((speaker,target),{}).get('forms',[])
    forms = {*names,''.join(names),*known}
    return forms | {HONORIFIC.sub('',form) for form in forms}


def addresses(text,speaker,target,db):
    candidates = {target} if target in db['roles'] else {
        receiver for caller,receiver in db['calls'] if caller==speaker and receiver in db['roles']}
    for match in VOCATIVE.finditer(text):
        term = match[1]
        stem = HONORIFIC.sub('',term)
        targets = {who for who in candidates if term in target_forms(db,speaker,who)
                   or stem and stem in target_forms(db,speaker,who)}
        if len(targets)==1:
            yield targets.pop(),term


def beat_context(beat,db,*,human=False):
    from voice_routing import resolve_speaker

    lore = beat.get('lore',{})
    speaker = resolve_speaker(beat['speaker']) or beat['speaker']
    target = lore.get('target') or beat.get('addressee')
    target = resolve_speaker(target) or target
    if target in NON_TARGETS:
        target = None
    text = beat['sub']['ja']
    terms = list(addresses(text,speaker,target,db)) if speaker in db['roles'] else []
    if not target and terms and len({who for who,_ in terms})==1:
        target=terms[0][0]
    declared=lore.get('address_term')
    chosen=[term for who,term in terms if who==target]
    if declared and (not human or declared in text):
        chosen.append(declared)
    lines=[{**lore,'speaker':speaker,'target':target,'address_term':term,'text':text,
            'persona_mode':lore.get('persona_mode',beat.get('persona'))}
           for term in dict.fromkeys(chosen or [None])]
    return lines


def issues(scene,brief,beat=None,*,human=False):
    db=guard.database()
    context=scene_context(scene,brief)
    if beat is not None:
        context['dialogue']=beat_context(beat,db,human=human)
        context['assertions']=beat.get('lore',{}).get('assertions',[])
        context['background_facts']=[]
    checked=guard.check_scene(context,db,strict_calls=True)
    for item in checked['issues']:
        code=item['code']
        if code=='MISSING_OR_UNKNOWN_PHASE' and context['phase'] is None:
            continue
        if beat is not None and code in {'UNSUPPORTED_CONTINUITY','AU_NOT_CANON','UNKNOWN_SPEAKER'}:
            # Side characters and narrators can write dialogue outside the canon profile index.
            continue
        severity=item['severity']
        if severity=='info' and code!='CALLNAME_NOT_DOCUMENTED':
            continue
        if human or code in {'UNKNOWN_TARGET','CALLNAME_NOT_DOCUMENTED'}:
            severity='warning'
        message=item['message']
        if code=='ADDRESS_UNATTESTED':
            entry=db['calls'][item['speaker'],item['target']]
            message=f"「{item['address_term']}」不在此称呼方向的已记录用法中"
            if entry.get('public_forms'):
                message+='；可核对「'+'」「'.join(entry['public_forms'])+'」'
        yield severity,f'{code} {message}'
