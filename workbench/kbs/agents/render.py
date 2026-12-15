"""用现有 Chromium 渲染器逐场编码，再挂接连续母带。"""
import json
import math
import os
from pathlib import Path
import shutil
from statistics import median
import subprocess
import sys
import uuid

import core
import director_tools
import media_qa
import review
from audio_tools import mix_project
from fish_segments import kana_mora
from kbs.pipeline import channels,events,graph,control,diagnostics
from kbs.sb import model,compile
from voiceless import is_voiceless


def assets_used(root,scene,catalog):
    urls=set()
    def visit(obj):
        if isinstance(obj,dict):
            for v in obj.values():
                visit(v)
        elif isinstance(obj,list):
            for v in obj:
                visit(v)
        elif isinstance(obj,str) and obj.startswith('/media/'):
            urls.add(obj)
    visit(scene)
    paths=set()
    for member in scene.get('cast',[]):
        who=member.get('character')
        outfit=next((o for o in catalog.get('outfits',[]) if o['id']==member.get('outfit')), {})
        url=outfit.get('url')
        if url:
            skeleton=core.asset_path(url.rstrip('/')+'/data.json').parent
            paths.update(p for p in skeleton.glob('*') if p.is_file())
        role=compile.roles().get(who,{})
        visit(role.get('avatar'))
        if member.get('silhouette'):
            visit(model.read(root/'library/silhouettes.json',{}).get(member['silhouette'],{}))
    for url in urls:
        if root!=core.ROOT and url.startswith('/media/library/'):
            paths.add(root/url.removeprefix('/media/'))
        elif root!=core.ROOT and url.startswith('/media/audio/'):
            paths.add(root/'work/audio'/url.split('/')[-1])
        else:
            paths.add(core.asset_path(url))
    return [(str(p),p.stat().st_mtime_ns,p.stat().st_size) if p.is_file() else (str(p),None,None) for p in sorted(paths)]


def delivery(folder,project,qa=None,skipped_blockers=None):
    checked=review.check(project['id'])
    plans=director_tools.plans(project)
    metrics=[p['metrics'] for p in plans]
    seconds=sum(p['seconds'] for p in metrics)
    body=sum(p['bodyEntries'] for p in metrics)
    entries,_=core.timeline(project)
    lines=[e['data'] for e in entries]
    recorded=[l for l in lines if l.get('audioDuration',0)>0]
    speeds=[kana_mora(l['text'])/l['audioDuration'] for l in recorded]
    gaps=[max(0,b['start']-a['start']-a['data']['audioDuration'])
          for a,b in zip(entries,entries[1:]) if a['data'].get('audioDuration') and a['scene']==b['scene']]
    rows=[('句内拍/秒（逐句中位数）',median(speeds) if speeds else None,4.6*.9,4.6*1.1,'≈4.6'),
          ('句间留白中位数（秒）',median(gaps) if gaps else None,.81,.99,'≈0.9'),
          ('身体动作/分',60*body/seconds if seconds else None,8,13,'8–13'),
          ('换页同步比例',sum(p['captionAlignedShare']*p['bodyEntries'] for p in metrics)/body if body else None,.6,1,'≥0.60'),
          ('字幕页/分',60*sum(p['captions'] for p in metrics)/seconds if seconds else None,11.7,14.3,'≈13')]
    text=['# '+project['title'],'','近似目标使用 ±10% 作报告判读。句间留白只统计同场相邻录音。','',
          '| 项目 | 实测 | 目标 | 达标 |','|---|---:|---:|---|']
    for label,v,low,high,target in rows:
        actual='无样本' if v is None else f'{v:.3f}'
        passed='无样本' if v is None else '是' if low<=v<=high else '否'
        text.append(f'| {label} | {actual} | {target} | {passed} |')
    if skipped_blockers:
        text.extend(['','## 导出前预检（force 跳过）','',
                     f'本次导出启用 `force: true`，共跳过 {len(skipped_blockers)} 项阻断：'])
        for item in skipped_blockers:
            loc='/'.join(str(x) for x in (item.get('scene'),item.get('line')) if x is not None)
            prefix=f'- [{item["code"]}] {loc}: ' if loc else f'- [{item["code"]}] '
            text.append(prefix+item['message'])
    text.extend(['','## 审片检查','',f'共 {len(checked["findings"])} 条。'])
    text.extend('- '+x['severity']+' · '+x['message'] for x in checked['findings'])
    if qa is not None:
        text.extend(['','## 成片质检','',media_qa.format_report(qa)])
    (folder/'delivery.md').write_text('\n'.join(text)+'\n',encoding='utf-8')


def invoke(args):
    p=subprocess.run(args,capture_output=True)
    if p.returncode:
        raise RuntimeError(Path(args[0]).stem+' 导出失败：'+p.stderr.decode('utf-8','replace')[-1500:])


def _audio_exists(root,url):
    if not url:
        return False
    if root!=core.ROOT and str(url).startswith('/media/audio/'):
        if (root/'work/audio'/str(url).split('/')[-1]).is_file():
            return True
    return review._exists(url)


def precheck(folder):
    """v11 导出前只读预检：与 review.export_precheck 返回同一结构。"""
    from kbs import router
    from kbs.pipeline import runner
    sb=model.read(folder/'storyboard.json')
    if sb is None:
        raise ValueError('找不到分镜作品 '+folder.name)
    root=folder.parent.parent
    measured=model.read(folder/'takes/measured.json',{})
    state=runner.state_of(folder)
    outfits_by_id={o['id']:o for o in core.catalog()['outfits']}
    anim_cache={}
    roles=compile.roles()
    blockers,warnings=[],[]
    audit_blocked_beats=set()
    silent_beats=set()
    for si,scene in enumerate(sb['scenes']):
        sid=scene['id']
        cast_outfits={}
        for who,role in roles.items():
            visual=sb.get('cast',{}).get(who,{}).get('visual','')
            if visual.startswith('silhouette:'):
                cast_outfits[who]=None
            elif role.get('defaultOutfit'):
                cast_outfits[who]=role['defaultOutfit']
        for member in scene.get('legacy',{}).get('cast',[]):
            who=member.get('character',member.get('idol'))
            if who:
                cast_outfits[who]=None if member.get('type')=='silhouette' else member.get('outfit')
        for beat in scene['beats']:
            bid=beat['id']
            speaker=beat['speaker']
            if beat.get('cuesInvalidated'):
                archived=beat.get('actingCuesArchived') or {}
                count=len(archived.get('cues') or [])
                blockers.append({
                    'code':'cues-invalidated',
                    'line':bid,
                    'scene':sid,
                    'sceneIndex':si,
                    'message':f'台词或字幕已改，原有 {count} 条句内演出区间已作废归档，请重写或确认沿用',
                    'archivedCount':count,
                })
            # 更新本句角色衣装并检测动作/表情缺失（走 catalog 缓存）
            for member in beat.get('legacy',{}).get('cast',[]):
                who=member.get('character',member.get('idol'))
                if who:
                    cast_outfits[who]=None if member.get('type')=='silhouette' else member.get('outfit')
            for stage_cue in beat.get('act',{}).get('stage',[]):
                if isinstance(stage_cue,dict) and stage_cue.get('outfit'):
                    who=stage_cue.get('who',stage_cue.get('character'))
                    if who:
                        cast_outfits[who]=stage_cue['outfit']
            outfit_id=cast_outfits.get(speaker) if speaker not in ('narrator','producer','president') else None
            if outfit_id:
                anim_info=review.get_outfit_animations(outfit_id,outfits_by_id,anim_cache)
                face_obj=beat.get('face') or {}
                act_obj=beat.get('act') or {}
                pseudo_line={
                    'motion':act_obj.get('motion'),
                    'face':face_obj.get('animation'),
                    'emotion':face_obj.get('expr'),
                    'actingCues':face_obj.get('cues') or [],
                }
                missing=review.check_line_outfit_actions(pseudo_line,outfit_id,anim_info)
                if missing:
                    names=list(dict.fromkeys(m['name'] for m in missing))
                    suggestions=list(dict.fromkeys(s for m in missing for s in m['suggestions']))
                    detail='、'.join(f"{m['field']}={m['name']}" for m in missing)
                    suggest_text='、'.join(suggestions) if suggestions else '无可用替代'
                    blockers.append({
                        'code':'outfit-missing-action',
                        'line':bid,
                        'scene':sid,
                        'sceneIndex':si,
                        'message':f'衣装 {outfit_id} 缺少动作：{detail}；建议改用：{suggest_text}',
                        'outfit':outfit_id,
                        'missing':missing,
                        'missingNames':names,
                        'suggestions':suggestions,
                    })
            data=measured.get(bid) or {}
            bstate=state.get('beats',{}).get(bid) or {}
            vstatus=(bstate.get('voice') or {}).get('status')
            engine=beat.get('voice',{}).get('engine')
            skip_tts=bool((beat.get('legacy') or {}).get('skipTts'))
            audio_url=data.get('audioPlayback') or data.get('audio')
            if is_voiceless(sb, beat):
                silent_beats.add(bid)
                continue
            if engine!='none' and not skip_tts:
                if not audio_url:
                    blockers.append({'code':'audio-missing','line':bid,'scene':sid,'sceneIndex':si,'message':'没有录音'})
                elif not _audio_exists(root,audio_url):
                    blockers.append({'code':'audio-file-missing','line':bid,'scene':sid,'sceneIndex':si,'message':'录音指向的文件不存在'})
                if vstatus=='stale':
                    blockers.append({'code':'audio-stale','line':bid,'scene':sid,'sceneIndex':si,'message':'文本或配音设置已改，需要重录'})
                take=data.get('fishTake') or data.get('irodoriTake') or {}
                audit=take.get('audit') if isinstance(take,dict) else None
                if not isinstance(audit,dict):
                    audit=data.get('audit') if isinstance(data.get('audit'),dict) else None
                if vstatus=='needs-listen' or (isinstance(audit,dict) and audit.get('passed') is False):
                    issues=(audit.get('issues') or []) if isinstance(audit,dict) else []
                    detail=', '.join(str(x) for x in issues) if issues else '待人工听审放行'
                    blockers.append({'code':'audit-failed','line':bid,'scene':sid,'sceneIndex':si,'message':'自检未过：'+detail})
                    audit_blocked_beats.add(bid)
                rate=(audit or {}).get('moraPerSecond') if isinstance(audit,dict) else None
                if isinstance(rate,(int,float)) and (rate<3.2 or rate>7.5):
                    warnings.append({'code':'speech-rate','line':bid,'scene':sid,'sceneIndex':si,
                                     'message':f'语速明显离群 {rate:g} mora/s（<3.2 或 >7.5），目标 4.6'})
            tags=beat.get('voice',{}).get('tags')
            if tags is not None:
                tag_issues=model.tag_errors(beat['sub']['ja'],tags)
                if tag_issues:
                    summary='；'.join(str(i.get('suggestion') or i.get('code') or i) for i in tag_issues[:3])
                    blockers.append({'code':'fish-text-invalid','line':bid,'scene':sid,'sceneIndex':si,'message':'配音标签无效：'+summary})
    for ticket in router.tickets(folder,opened=True):
        scope=ticket.get('scope') or {}
        bid=scope.get('beat')
        sid=scope.get('scene')
        if ticket.get('intent')=='voice-qa' and bid not in audit_blocked_beats and bid not in silent_beats:
            blockers.append({'code':'voice-qa-open','line':bid,'scene':sid,
                             'message':'存在未处理的语音听审工单：'+str(ticket.get('text',''))})
    qa_data=model.read(folder/'media-qa.json')
    if isinstance(qa_data,dict) and qa_data.get('passed') is False:
        summary='；'.join(str(x.get('message') or x.get('code') or x) if isinstance(x,dict) else str(x)
                         for x in (qa_data.get('issues') or [])[:5]) or str(qa_data.get('error') or '质检未通过')
        warnings.append({'code':'media-qa-failed','line':None,'scene':None,'message':'成片质检未通过：'+summary})
    return {'ok':not blockers,'project':sb['id'],'blockers':blockers,'warnings':warnings}


def eligible(folder,*,force=False):
    from kbs.pipeline import runner
    summary=runner.summary(folder)
    rows=runner.state_of(folder)['scenes']
    if not summary['release'] or any(g['status']!='released' for g in summary['release'].values()):
        raise ValueError('等待全部场放行')
    if any(rows.get(s,{}).get('mix',{}).get('status')!='done' for s in summary['release']):
        raise ValueError('等待本场完成混音')
    checked=precheck(folder)
    if not checked['ok'] and not force:
        top=checked['blockers'][:5]
        first_line=next((b['line'] for b in checked['blockers'] if b.get('line')),None)
        header=f"导出前预检未通过，共 {len(checked['blockers'])} 项阻断"
        if first_line:
            header+=f"（首句 {first_line}）"
        lines=[header+'：']
        for item in top:
            loc='/'.join(str(x) for x in (item.get('scene'),item.get('line')) if x is not None)
            lines.append(f"- [{item['code']}] {loc}: {item['message']}" if loc else f"- [{item['code']}] {item['message']}")
        raise ValueError('\n'.join(lines))
    return checked


def chunk_plan(folder,project,catalog):
    spans=core.scene_times(project)
    if not spans:
        raise ValueError('没有可导出的镜头')
    header={k:v for k,v in project.items() if k!='scenes'}
    chunks=[]
    for i,span in enumerate(spans):
        start=round(span['start']*30)
        end=round(spans[i+1]['start']*30) if i+1<len(spans) else math.ceil(span['end']*30)
        scene=project['scenes'][span['scene']]
        stamps=assets_used(folder.parent.parent,scene,catalog)
        key=graph.digest(header,scene,start,end,stamps,'nvenc-p5-cq20-1080p30')
        chunks.append((start,end,folder/'chunks'/(key+'.mp4')))
    return chunks


def export(folder,force=False):
    try:
        return export_project(folder,force)
    except control.Cancelled:
        events.emit(folder,{},'export','pending','导出已取消')
        raise
    except Exception as exc:
        msg=diagnostics.record(folder,'export',{},exc)
        events.emit(folder,{},'export','failed',msg)
        raise


def export_project(folder,force):
    root=folder.parent.parent
    output=root/'outputs'/(folder.name+'.mp4')
    job=root/'work/jobs'/folder.name
    ffmpeg=core.resolve_ffmpeg()
    with model.mutex(folder/'.export.lock'):
        pre=eligible(folder,force=force)
        skipped_blockers=pre['blockers'] if force and not pre['ok'] else []
        project=compile.publish(folder)
        catalog=core.catalog()
        chunks=chunk_plan(folder,project,catalog)
        fingerprint=graph.digest([p.stem for _,_,p in chunks])
        receipt=folder/'export.json'
        if not force and model.read(receipt,{}).get('key')==fingerprint and output.is_file() and (folder/'delivery.md').exists():
            return {'file':str(output),'cached':True}
        job.mkdir(parents=True,exist_ok=True)
        output.parent.mkdir(exist_ok=True)
        (folder/'chunks').mkdir(exist_ok=True)
        temp=output.with_name(output.stem+'.'+uuid.uuid4().hex+'.mp4')
        events.emit(folder,{},'export','running','开始分场导出')
        try:
            model.write(job/'project.json',project)
            model.write(job/'catalog.json',catalog)
            mix_project(project,job/'mix.wav')
            with channels.acquire(root,'render',lambda m:events.emit(folder,{},'export','queued',m)):
                for start,end,path in chunks:
                    control.checkpoint()
                    if not force and path.is_file() and path.stat().st_size:
                        continue
                    part=path.with_suffix('.partial.mp4')
                    try:
                        invoke(['node',str(core.ROOT/'render_video.mjs'),'--url',f"http://127.0.0.1:{core.CONFIG['port']}/render.html?job={folder.name}",
                                '--job',str(job),'--output',str(part),'--width','1920','--fps','30','--start-frame',str(start),
                                '--frame-count',str(end-start),'--audio-offset',str(start/30),'--playwright',core.CONFIG['playwright_module'],
                                '--ffmpeg-bin',ffmpeg,'--stage-python',sys.executable,'--codec','nvenc','--preset','p5','--crf','20','--no-webcodecs'])
                        if not part.stat().st_size:
                            raise ValueError('渲染器返回空文件')
                        os.replace(part,path)
                    finally:
                        part.unlink(missing_ok=True)
                playlist=folder/'chunks/concat.txt'
                playlist.write_text(''.join("file '"+p.name+"'\n" for _,_,p in chunks),encoding='utf-8')
                invoke([ffmpeg,'-y','-v','error','-f','concat','-safe','1','-i',str(playlist),'-i',str(job/'mix.wav'),
                        '-map','0:v:0','-map','1:a:0','-c:v','copy','-c:a','aac','-b:a','192k','-ar','48000','-ac','2',
                        '-movflags','+faststart',str(temp)])
            with model.guard(folder):
                control.checkpoint()
                post_pre=eligible(folder,force=force)
                if force and not post_pre['ok']:
                    skipped_blockers=post_pre['blockers']
                if compile.build(model.read(folder/'storyboard.json'),model.read(folder/'takes/measured.json',{}))[0]!=project:
                    raise ValueError('导出期间分镜已改，需重试')
                if chunks!=chunk_plan(folder,project,core.catalog()) or not temp.is_file() or not temp.stat().st_size:
                    raise ValueError('素材已变更或拼接结果为空，需重新导出')
                os.replace(temp,output)
                qa=media_qa.verify_media(output,expected_seconds=core.timeline(project)[1])
                model.write(folder/'media-qa.json',qa)
                model.write(media_qa.sidecar_path(output),qa)
                delivery(folder,project,qa,skipped_blockers=skipped_blockers)
                model.write(receipt,{'key':fingerprint,'mediaQaPassed':qa['passed'],
                                     'forced':bool(skipped_blockers),'skippedBlockers':skipped_blockers})
                events.emit(folder,{},'export','done',output.name)
            return {'file':str(output),'cached':False,'mediaQa':qa,
                    **({'forced':True,'skippedBlockers':skipped_blockers} if skipped_blockers else {})}
        finally:
            temp.unlink(missing_ok=True)
