"""CreativeBrief 1.0 intake for the seven 283 source modes."""
from hashlib import sha256
from pathlib import Path
import re

from kbs.sb import model


SCHEMA = model.read(Path(__file__).with_name('creative_brief.schema.json'))
MODES = SCHEMA['properties']['source_mode']['enum']
CANON = SCHEMA['properties']['canon']['properties']
INTENT = SCHEMA['properties']['creative_intent']['properties']
MINUTES = {'short':5,'medium':12,'long':30}


def arguments(parser):
    parser.add_argument('--source',choices=MODES,default='user_idea')
    parser.add_argument('--title')
    parser.add_argument('--draft',type=Path)
    parser.add_argument('--draft-format',choices=('auto','markup','bilingual','text'),default='auto')
    parser.add_argument('--rights-confirmed',action='store_true')
    parser.add_argument('--inspiration',help='High-level community motif')
    parser.add_argument('--inspiration-source',help='Source title or URL')
    parser.add_argument('--variation',help='Independent treatment of the motif')
    parser.add_argument('--au-fact')
    parser.add_argument('--au-rule')
    parser.add_argument('--au-reason')
    parser.add_argument('--crossover',help='Second world ID')
    parser.add_argument('--meeting-rule')
    parser.add_argument('--world-source',choices=CANON['crossover_worlds']['items']['properties']['source_type']['enum'],
                        default='original')
    parser.add_argument('--world-constraint',action='append')
    parser.add_argument('--benchmark',help='Private format or production metric to compare')
    parser.add_argument('--phase',choices=CANON['phase']['enum'])
    parser.add_argument('--spoiler-tier',type=int,choices=(0,1,2),default=1)
    parser.add_argument('--format',choices=INTENT['format']['enum'])
    parser.add_argument('--minutes',type=float)
    parser.add_argument('--protect',action='append')
    parser.add_argument('--allow-revision',action='append')
    parser.add_argument('--avoid',action='append')
    parser.add_argument('--propose-count',type=int,default=4)
    parser.add_argument('--iterate-rounds',type=int,default=2)


def validate(value):
    model.check(value,SCHEMA,'CreativeBrief')
    mode=value['source_mode']
    if mode=='owned_draft':
        for draft in value['draft_refs']:
            if not draft['user_claims_edit_rights'] or draft.get('immutable_original') is not True:
                raise ValueError('owned_draft requires --rights-confirmed and an immutable original')
    if mode=='au_hypothesis' and not value['canon'].get('au_changes'):
        raise ValueError('au_hypothesis requires a declared canon change')
    if mode=='community_inspiration':
        source_types={'community_summary','third_party_fanwork','bilibili_metadata'}
        if not any(p['origin'] in source_types and p['usage']=='motif_only' for p in value['provenance']):
            raise ValueError('community_inspiration requires motif provenance')
    return value


def required(args,*fields):
    values = tuple((args.get(name) or '').strip() for name in fields)
    if not all(values):
        raise ValueError('请提供 '+', '.join('--'+name.replace('_','-') for name in fields))
    return values


def prepare(identity,args):
    from kbs.sb import importers

    mode=args.get('source','user_idea')
    if mode not in MODES:
        raise ValueError('未知剧本来源 '+str(mode))
    if mode!='owned_draft' and args.get('draft'):
        raise ValueError('--draft 需要 --source owned_draft')
    brief_id=re.sub(r'[^a-z0-9_-]','-',identity.lower())[:64]
    if len(brief_id)<4 or not brief_id[0].isalnum():
        brief_id=('sb-'+brief_id)[:64]
    idea=(args.get('idea') or '').strip()
    canon=dict(continuity='enza_game_main',phase=args.get('phase') or 'cometik',
               spoiler_tier=args.get('spoiler_tier',1),relationship_policy='canon_strict')
    provenance=[]
    mode_fields={}
    imported=None
    owned=mode=='owned_draft'
    default_format='visual_novel'
    seed=idea
    if owned:
        if args.get('rights_confirmed') is not True:
            raise ValueError('owned_draft requires --rights-confirmed')
        if not args.get('draft'):
            raise ValueError('owned_draft requires --draft')
        path=Path(args['draft']).resolve()
        raw=path.read_bytes()
        imported=importers.from_owned_draft(raw,identity,args.get('draft_format','auto'))
        source_id='draft'
        mode_fields['draft_refs']=[dict(source_id=source_id,local_path=str(path),user_claims_edit_rights=True,
                                        immutable_original=True,source_sha256=sha256(raw).hexdigest(),
                                        locked_paragraph_ids=imported[2])]
        provenance.append(dict(source_id=source_id,origin='user_owned',usage='continue_with_rights',
                               license_status='owned',evidence_tier='original'))
        seed=idea or '沿用用户已导入并锁定的草稿'
    elif mode=='community_inspiration':
        motif,variation=required(args,'inspiration','variation')
        source=(args.get('inspiration_source') or motif).strip()
        provenance.append(dict(source_id='community',origin='community_summary',usage='motif_only',
                               title=source,license_status='unknown',evidence_tier='community'))
        if source.startswith(('https://','http://')):
            provenance[-1]['url']=source
        mode_fields['community_inspiration']=dict(motifs=[motif],reference_metadata_only=True,
                                                  independent_variation=variation,similarity_review_required=True)
        seed=idea or variation
    elif mode=='au_hypothesis':
        fact,rule,reason=required(args,'au_fact','au_rule','au_reason')
        canon.update(phase=args.get('phase') or 'au_custom',relationship_policy='canon_plus_declared_au',
                     au_changes=[dict(fact=fact,new_rule=rule,reason=reason)])
        seed=idea or rule
    elif mode=='crossover':
        world,meeting=required(args,'crossover','meeting_rule')
        canon.update(relationship_policy='crossover_with_separate_lore',
                     crossover_worlds=[dict(world_id=world,source_type=args.get('world_source','original'),
                                            meeting_rule=meeting,cross_world_constraints=args.get('world_constraint') or [])])
        default_format='crossover_story'
        seed=idea or meeting
    elif mode=='gemini_original':
        seed=idea or '围绕所选人物构思原创故事'
        provenance.append(dict(source_id='ideation',origin='original_ai',usage='continue_with_rights',
                               license_status='not_applicable',evidence_tier='original'))
    elif mode=='technical_benchmark':
        reference=(args.get('benchmark') or idea).strip()
        provenance.append(dict(source_id='benchmark',origin='community_summary',usage='format_benchmark',
                               title=reference,license_status='unknown',evidence_tier='unknown'))
        seed=idea or reference
    else:
        provenance.append(dict(source_id='idea',origin='user_owned',usage='continue_with_rights',
                               license_status='owned',evidence_tier='original'))
    if not seed:
        raise ValueError('请填写灵感 (--idea) 或技术对照目标 (--benchmark)')

    cast=list(args.get('cast',[]))
    if owned:
        cast=list(dict.fromkeys([*cast,*(b['speaker'] for s in imported[0]['scenes'] for b in s['beats'])]))
    title=(args.get('title') or (imported[0]['title'] if owned else idea) or identity).strip()
    if len(title)<2 and not args.get('title'):
        title=(title+' 草稿').strip()
    minutes=args.get('minutes')
    if minutes is None:
        minutes=MINUTES[args.get('length','short')]
    intent=dict(format=args.get('format') or default_format,target_minutes=minutes,
                tone=[args.get('tone') or '待定'],characters=cast or ['待定'],
                protected_elements=args.get('protect') or [],revision_permissions=args.get('allow_revision') or [],
                human_bgm_locked=True,avoid=args.get('avoid') or [])
    approval=dict(script_locked=owned,human_final_review_required=True,external_release_allowed=False)
    ideation=dict(propose_count=args.get('propose_count',4),iterate_rounds=args.get('iterate_rounds',2),
                  selection_policy='continue_user_draft' if owned else 'autonomous_rank_then_user_final')
    value=dict(schema_version='1.0',brief_id=brief_id,source_mode=mode,title=title,story_seed=seed,
               provenance=provenance,canon=canon,creative_intent=intent,approval=approval,
               gemini_ideation=ideation,**mode_fields)
    return validate(value),imported,cast
