# -*- coding: utf-8 -*-
"""Directed address + timeline + relationship checker for Shiny Colors stories.

No LLM/voice generation occurs here. Unknown facts must remain unknown.
Use with scripts BEFORE handing work to Gemini/Codex/Fish.
"""
from functools import lru_cache
import json
from pathlib import Path
import os
from core import CONFIG

DATA = Path(__file__).with_name("data")


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


@lru_cache(maxsize=2)
def database(use_private=True):
    roles=read(DATA/"character_profiles.json")
    rel=read(DATA/"canon_relationships.json")
    curated=read(DATA/"core_callnames.json")
    try:
        private=os.environ.get('KAIBUN_CALLNAME_MATRIX') or CONFIG.get('callname_matrix')
        local=read(Path(private)) if use_private and private and Path(private).is_file() else None
    except (OSError,ValueError):
        local=None
    call_index={(e["speaker"],e["target"]):{**e,"public_forms":e["forms"]} for e in curated["pairs"]}
    for entry in (local or {}).get("directed_call_names",[]):
        key=entry["speaker"],entry["target"]
        public=call_index.get(key,{}).get("public_forms",[])
        call_index[key]={**entry,"public_forms":public,"forms":list(dict.fromkeys(entry["forms"]+public))}
    persons={x["id"]:x for x in roles["characters"]}
    phase_rank={x["id"]:x["rank"] for x in rel["phase_order"]}
    return {"roles":persons,"relations":rel,"calls":call_index,"phase_rank":phase_rank,
            "source_scope":"complete_private" if local else "curated_public",
            "documented_pairs":len(call_index)}
def issue(code,severity,message,**kw):
    return {"code":code,"severity":severity,"message":message,**kw}

def check_scene(scene,db=None,*,strict_calls=False):
    db=db or database()
    issues=[];dialogs=[]
    if scene.get("continuity","enza_game_main")!="enza_game_main":
        issues.append(issue("UNSUPPORTED_CONTINUITY","warning",
           "当前知识库只保证enza主线；动画、シャニソン和AU要独立指定规则"))
    phases=db["phase_rank"]
    phase=scene.get("phase")
    if phase not in phases and phase!="au_custom":
        issues.append(issue("MISSING_OR_UNKNOWN_PHASE","warning",
           "请选择明确剧情阶段，尤其涉及路加/SHHis/CoMETIK时"))
    rank=phases.get(phase,phases["cometik"])
    au=set(scene.get("alternate_universe_overrides",[]))
    if au:
        issues.append(issue("AU_NOT_CANON","info",
             "已声明架空修改，以下正史冲突不被视为官方设定改变",overrides=sorted(au)))
    roles=db["roles"]
    for idx,line in enumerate(scene.get("dialogue",[]),start=1):
        speaker=line.get("speaker");target=line.get("target")
        if speaker not in roles:
            issues.append(issue("UNKNOWN_SPEAKER","error","台词说话者不存在于角色ID表",line=idx,speaker=speaker))
            continue
        if target and target not in roles:
            issues.append(issue("UNKNOWN_TARGET","error","台词的受话者ID不存在",line=idx,target=target))
            continue
        if rank<2 and speaker=="luca" and line.get("agency")=="283":
            issues.append(issue("LUCA_283_TOO_EARLY","error",
                "路加在2023年4月之前不属于283事务所",line=idx))
        if rank<3 and line.get("unit","").lower()=="cometik":
            issues.append(issue("COMETIK_PRE_DEBUT","error",
                "CoMETIK在此阶段尚未登场",line=idx))
        if rank==0 and line.get("unit","").casefold()=="shhis":
            issues.append(issue("SHHIS_PRE_DEBUT","error","SHHis在此阶段尚未登场",line=idx))
        if speaker=="fuyuko":
            mode=line.get("persona_mode")
            if not mode:
                issues.append(issue("FUYUKO_MODE_UNSPECIFIED","warning",
                    "冬优子需要明确idol_public或unmasked;「ふゆ」不等于另一个人格",line=idx))
            if mode=="unmasked" and ("fans" in line.get("audience",[]) or "strangers" in line.get("audience",[])):
                issues.append(issue("FUYUKO_PUBLIC_UNMASKED","warning",
                    "在人前使用冬优子的素颜语气需要剧情解释/秘密是否已公开",line=idx))
        if speaker=="tenka" and line.get("family_role")=="younger":
            issues.append(issue("TENKA_NOT_YOUNGER","error",
                 "甜花是双胞胎姐姐而非妹妹",line=idx))
        if speaker=="amana" and line.get("family_role")=="older":
            issues.append(issue("AMANA_NOT_OLDER","error",
                 "甘奈是双胞胎妹妹而非姐姐",line=idx))
        if target:
            key=(speaker,target)
            forms=db["calls"].get(key)
            chosen=line.get("address_term")
            if forms:
                cand=forms["forms"]
                if chosen:
                    if chosen not in cand:
                        issues.append(issue("ADDRESS_UNATTESTED","error" if strict_calls else "warning",
                            "所用称呼不在社区表收录的候选中；可能有其它剧情出处，请人工确认",
                            line=idx,speaker=speaker,target=target,address_term=chosen,
                            expected_candidates=cand,source_url=forms["source_url"]))
                    elif len(cand)>1:
                        evidence=next((v for v in forms.get("variant_provenance",forms.get("variant_notes",[]))
                                       if v["form"]==chosen),{})
                        issue_msg="此方向存在多种称呼：必须核对具体时期/场合"
                        if evidence.get("context_status")=="work_form" and line.get("context")!="work":
                            issues.append(issue("WORK_FORM_OUTSIDE_WORK","warning",
                               "此称呼有工作场景限定证据，家庭场景可能不合适",line=idx,
                               address_term=chosen,source_url=forms["source_url"]))
                        issues.append(issue("ADDRESS_VARIANT_NEEDS_CONTEXT","info",issue_msg,
                           line=idx,selected=chosen,alternatives=cand,source_url=forms["source_url"]))
                else:
                    issues.append(issue("ADDRESS_NOT_SPECIFIED","warning",
                        "台词已指定受话者但没有单独声明称呼；不得由AI擅自猜一个",
                        line=idx,speaker=speaker,target=target,candidates=cand,
                        source_url=forms["source_url"]))
                dialogs.append({"line":idx,"speaker":speaker,"target":target,"found":True,
                                "forms":cand,"source_url":forms["source_url"]})
            else:
                issues.append(issue("CALLNAME_NOT_DOCUMENTED","info",
                    "这个方向的称呼缺乏该数据库证据，不等于一定不存在；需要查原始场景",
                    line=idx,speaker=speaker,target=target))
                dialogs.append({"line":idx,"speaker":speaker,"target":target,"found":False,"forms":[]})
        if rank<2 and speaker=="luca" and line.get("joined_283")==True:
            issues.append(issue("LUCA_MEMBERSHIP_PRE_JOIN","error","路加还未加入283",line=idx))
    graph={(x["subject"],x["predicate"],x["object"]):x for x in db["relations"]["directed_facts"]}
    noct={"toru","madoka","koito","hinana"}
    for idx,claim in enumerate(scene.get("assertions",[]),start=1):
        subj,pred,obj=claim.get("subject"),claim.get("predicate"),claim.get("object")
        key=(subj,pred,obj)
        is_au=(claim.get("au_override") is True and pred in au)
        if key in graph:
            fact=graph[key]
            requirement=fact.get("valid_phase","all")
            if requirement in phases and rank<phases[requirement]:
                issues.append(issue("CANON_FACT_PREMATURE","error",
                    "此事实属于更晚剧情阶段，当前剧情中尚未发生",assertion=idx,
                    required_phase=requirement,source_url=fact["source_url"]))
            if fact.get("spoiler_tier",0)>=2 and int(scene.get("writer_spoiler_tier",1))<2:
                issues.append(issue("SPOILER_KNOWLEDGE_NOT_OPEN","warning",
                    "关系事实虽属正史，但当前剧本尚未授权角色/叙事知道该秘密",
                    assertion=idx,source_url=fact["source_url"]))
            knower=claim.get("knower")
            if knower:
                knowledge=scene.get("knowledge",{}).get(knower,{})
                known=fact["id"] in knowledge.get("knows",[])
                denied=fact["id"] in knowledge.get("does_not_know",[])
                if denied or fact.get("spoiler_tier",0)>=2 and not known:
                    issues.append(issue("CHARACTER_KNOWLEDGE_NOT_ESTABLISHED","warning",
                        f"{knower} 的知情表尚未确立这项事实",assertion=idx,fact=fact["id"]))
            continue
        contradiction=None
        if subj=="amana" and obj=="tenka" and pred=="older_twin_sister_of":
            contradiction="甘奈是妹妹，甜花是姐姐"
        elif subj=="tenka" and obj=="amana" and pred=="younger_twin_sister_of":
            contradiction="甜花是姐姐，甘奈是妹妹"
        elif subj=="nichika" and obj=="hazuki" and pred=="older_sister_of":
            contradiction="日花是叶月的妹妹"
        elif subj=="producer" and obj=="president" and pred in ("same_person_as","identical_to"):
            contradiction="现任闪P与社长不是同一人"
        elif subj=="producer" and obj=="nami" and pred=="formerly_produced":
            contradiction="八雲なみ曾经由社长天井努负责，不是闪P"
        elif subj in noct and obj in noct and subj!=obj and pred=="first_met_at_283":
            contradiction="noctchill四人有童年相识的关系"
        elif subj=="president" and obj=="luca" and pred=="father_of":
            contradiction="官方没有足够证据确认社长是路加父亲；不得称为正史"
        elif subj=="fuyuko" and pred=="two_independent_personalities":
            contradiction="ふゆ是偶像角色形象，不是另一个独立人格"
        if contradiction:
            issues.append(issue("CANON_CONTRADICTION","warning" if is_au else "error",
                contradiction,assertion=idx,claim=claim,au_override=is_au))
        else:
            issues.append(issue("CLAIM_UNVERIFIED","warning",
                "关系断言不在已核实事实中；需原始剧情或明确标注同人设定",
                assertion=idx,claim=claim))
    if rank<2:
        for x in scene.get("background_facts",[]):
            if x in ("luca_member_of_283","cometik_exists"):
                issues.append(issue("FUTURE_TIMELINE_FACT","error","此背景属于未来剧情阶段",fact=x))
    checks={"errors":sum(i["severity"]=="error" for i in issues),
            "warnings":sum(i["severity"]=="warning" for i in issues),
            "info":sum(i["severity"]=="info" for i in issues)}
    return {"scene_id":scene.get("scene_id"),"phase":phase,
            "status":"BLOCKED" if checks["errors"] else ("REVIEW" if checks["warnings"] else "PASS"),
            "checks":checks,"issues":issues,"dialogue_source_checks":dialogs,
            "callname_coverage":db["source_scope"],
            "uncertainty_policy":"No source is not proof of falsehood; do not invent canonical facts."}

def scene_context(scene,db=None):
    db=db or database()
    result=check_scene(scene,db)
    chars=set(scene.get("participants",[]))
    for line in scene.get("dialogue",[]):
        if line.get("speaker"):chars.add(line["speaker"])
        if line.get("target"):chars.add(line["target"])
    spoiler=int(scene.get("writer_spoiler_tier",1))
    if spoiler not in (0,1,2):raise ValueError("writer_spoiler_tier must be 0, 1 or 2")
    # Redact hidden truths from AI context unless the requested story stage allows it.
    profiles=[]
    for ident in sorted(chars):
        if ident not in db["roles"]:continue
        p=json.loads(json.dumps(db["roles"][ident],ensure_ascii=False))
        if spoiler<2:
            if ident in ("luca","mikoto"):
                p["additional_canon"].pop("mother_id",None)
                p["additional_canon"].pop("former_duo_partner",None)
            if ident=="president":
                p["profile_summary_zh"]="283事务所社长，和现任制作人不是同一人；过去经历尚未解锁。"
                p["additional_canon"].pop("past_production_idol",None)
            if ident=="nami":
                p["profile_summary_zh"]="前偶像；当前场景未开放其私密家庭背景。"
                p["additional_canon"].clear()
        profiles.append(p)
    source_facts=[f for f in db["relations"]["directed_facts"] if
        (f["subject"] in chars or f["object"] in chars) and f["spoiler_tier"]<=spoiler]
    writer_only_facts=[f for f in source_facts if f["spoiler_tier"]>=1]
    modes_all=read(DATA/"persona_and_address_modes.json")["modes"]
    hidden_mode_ids={"luca_before_283","mikoto_luca_past","president_producer_roles"}
    scene_modes=[m for m in modes_all if m["character_id"] in chars and
                 (spoiler>=2 or m["id"] not in hidden_mode_ids)]
    evidence=[{"speaker":x["speaker"],"target":x["target"],"forms":x["forms"],
               "source_url":x["source_url"],"context_required":len(x["forms"])>1}
              for x in db["calls"].values() if x["speaker"] in chars and x["target"] in chars]
    return {"scene":scene,"preflight":result,"profiles":profiles,
            "call_names":evidence,"persona_modes":scene_modes,
            "canon_facts":source_facts,
            "writer_only_spoilers":writer_only_facts,
            "writing_rules":["Writer knows facts, characters only know what this scene explicitly establishes.",
                "Use directed callnames and first-person pronouns; blank calls are unknown, not default honorifics.",
                "Retain correct twin age order and Noctchill childhood ties.",
                "Fuyuko's ふゆ is a social persona, NOT a separate person.",
                "Do not put Ruka at 283 or CoMETIK before the corresponding debut phase.",
                "Do not merge the current Shiny producer with president Tsutomu's past with Nami.",
                "If a call has several attested forms, choose based on explicitly established event/persona context; otherwise request review.",
                "AU departures must be explicitly tagged and cannot be presented as official canon.",
                "Original game dialogues are not supplied; write original lines in character, never copy copyrighted scenes."]}

