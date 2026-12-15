"""录音缓存与逐次自检。"""
from datetime import datetime,timezone
from difflib import SequenceMatcher
import hashlib
import json
import math
from pathlib import Path
import os
import re
import shutil
import tempfile
import time
import wave

from core import CONFIG,ROOT,LIBRARY
from kbs.sb import model
from kbs.sb.compile import estimate
from kbs.pipeline.channels import acquire
from speech_review import qa_hallucination,qa_kana

MAX_REUSE_DEPTH = 8
_REUSE_PARAM_KEYS = (
    'seed', 'takes', 'top_p', 'top_k', 'caption',
    'cfg_scale', 'cfg_scale_text', 'cfg_scale_speaker', 'cfg_scale_caption',
    'guidance_scale', 'guidance_scale_text', 'guidance_scale_speaker', 'guidance_scale_caption',
    'num_steps', 'num_inference_steps', 'max_ref_seconds', 'decode_mode',
    'context_kv_cache', 'use_ref_text', 'emotion', 'reverb', 'breath', 'emphasis',
)


def audio_link(root,key,source):
    dest=root/'work'/'audio'/('kbs-'+key+'.wav')
    dest.parent.mkdir(parents=True,exist_ok=True)
    if not dest.exists():
        try:
            os.link(source,dest)
        except FileExistsError:
            pass
        except OSError:
            with tempfile.NamedTemporaryFile(dir=dest.parent,delete=False) as f:
                temp=Path(f.name)
            try:
                shutil.copyfile(source,temp)
                os.replace(temp,dest)
            finally:
                temp.unlink(missing_ok=True)
    return '/media/audio/'+dest.name


def fake(path,line,v):
    duration=estimate(line['text'])/v['speed']
    with wave.open(str(path),'wb') as out:
        out.setparams((1,2,16000,0,'NONE',''))
        out.writeframes(bytes(round(duration*16000)*2))
    return dict(passed=True,engine='fake',wordTimes=[],duration=duration)


def segments(line,v):
    import fish_segments
    from speech_readings import normalize_reading
    parts=v.get('segments','auto')
    if parts=='auto':
        parts=fish_segments.plan(v['tags'])
    else:
        parts=[dict(p,tags=p.get('tags',[]),gapAfter=p.get('gapAfter',0)) for p in parts]
        normalize=lambda s: ''.join(c for c in normalize_reading(s,extended=True) if c.isalnum())
        if normalize(''.join(p['text'] for p in parts))!=normalize(line['text']):
            raise ValueError('手动分段与日文不一致')
    pauses=v.get('pauses','auto')
    if pauses!='auto':
        if len(pauses)!=len(parts)-1:
            raise ValueError('停顿数量与分段不匹配')
        parts=[dict(p,gapAfter=pauses[i] if i<len(pauses) else 0) for i,p in enumerate(parts)]
    return parts


def concatenate(path,files):
    with wave.open(str(path),'wb') as out:
        for i,(src,gap) in enumerate(files):
            with wave.open(str(src),'rb') as inp:
                if i==0:
                    out.setparams(inp.getparams())
                if (out.getnchannels(),out.getsampwidth(),out.getframerate())!=(inp.getnchannels(),inp.getsampwidth(),inp.getframerate()):
                    raise ValueError('分段采样格式不同')
                out.writeframes(inp.readframes(inp.getnframes()))
                out.writeframes(bytes(round(gap*out.getframerate())*out.getnchannels()*out.getsampwidth()))


def fish_candidate(line, request, v, options, planned=None):
    import fish_segments as fs
    count=min(8,max(1,v.get('takes',4)))
    offset=(abs(int(v['seed']))+1)*8 if 'seed' in v else None
    return fs.produce_line(line,request,v['speed'],count,v['character'],planned=planned,
                           take_offset=offset,detailed=True,**options)


def fish_request(text):
    from speech_text import spoken_body
    return spoken_body(re.sub(r'…+\s+','[long pause] ',text),'break',readings=False)


def fish_plan(line,v,request,rung,baseline):
    import fish_segments as fs
    from emotion_tags import degrade

    if v['segments']!='auto':
        result=[]
        for p in segments(line,v):
            tagged=' '.join([*('['+tag+']' for tag in p['tags']),p['text']])
            pieces=fs.plan(degrade(fish_request(tagged),rung))
            if not pieces:
                raise ValueError('手动分段没有可朗读文本')
            pieces[-1]['gapAfter']=p['gapAfter']
            result.extend(pieces)
        return result

    result=segments(line,{**v,'tags':request,'pauses':'auto'})
    if len(result)<len(baseline):
        # A lower rung can remove the tag that created a boundary.
        # Keep the original pieces and use the tags active at each piece.
        def chars(text):
            return sum(c.isalnum() for c in text)
        offset=0
        active=iter(result)
        part=next(active)
        end=chars(part['text'])
        result=[]
        for p in baseline:
            while offset>=end:
                part=next(active)
                end+=chars(part['text'])
            result.append({**p,'tags':part['tags']})
            offset+=chars(p['text'])
    if v['pauses']!='auto':
        if len(v['pauses'])!=len(result)-1:
            raise ValueError('停顿数量与分段不匹配')
        result=[dict(p,gapAfter=gap) for p,gap in zip(result,[*v['pauses'],0])]
    return result


def joined_context_matches(q,parts):
    short_parts=[i for i,p in enumerate(parts) if p['audit']['passed'] and p['audit']['mora']<=3
                 and (p['audit'].get('similarity') or 0)>=.85]
    if not short_parts:
        return False
    from pykakasi import kakasi
    reader=kakasi()
    spoken=[qa_kana(p['text'],reader) for p in parts]
    expected=qa_kana(q.get('expectedReading') or q.get('expected',''),reader)
    heard=qa_kana(q.get('transcript',''),reader)
    if ''.join(spoken)!=expected or not heard:
        return False
    edits=SequenceMatcher(None,expected,heard).get_opcodes()
    for i in short_parts:
        start=sum(map(len,spoken[:i]))
        end=start+len(spoken[i])
        if start==end:
            continue
        rest=[]
        changed=False
        for kind,exp_start,exp_end,asr_start,asr_end in edits:
            if kind=='equal':
                before=max(0,min(start,exp_end)-exp_start)
                after=max(0,exp_end-max(end,exp_start))
                rest.extend((heard[asr_start:asr_start+before],heard[asr_end-after:asr_end]))
            elif (kind=='insert' and start<exp_start<end) or (
                    kind!='insert' and start<=exp_start and exp_end<=end):
                changed=True
            else:
                # Keep edits that touch the rest of the line, including insertions at a join.
                rest.append(heard[asr_start:asr_end])
        body=expected[:start]+expected[end:]
        if changed and body and SequenceMatcher(None,body,''.join(rest)).ratio()>=.80:
            return True
    return False


def fish_whole_issues(q,parts,segments_passed):
    gate=q.get('transcriptGate',{})
    reasons=gate.get('reasons',[])
    similarity=q.get('similarity')
    issues=[]
    if q.get('unexpectedVocalizations') or q.get('humCount',0):
        issues.append('vocal-sound')
    # The QA service excludes hallucinations from passed without adding a gate reason.
    if q.get('hallucination') or qa_hallucination(q.get('expected',''),q.get('transcript','')):
        issues.append('hallucination')
    peak=q.get('peak',q.get('acoustic',{}).get('peak'))
    if peak is None or not math.isfinite(peak) or peak<.05:
        issues.append('low-peak')
    valid_similarity=similarity is not None and math.isfinite(similarity)
    if (not issues and valid_similarity and q.get('passed') is False and gate.get('passed') is False
            and reasons==['transcript-mismatch'] and segments_passed and len(parts)>1
            and joined_context_matches(q,parts)):
        return [],['joined-transcript-context']
    issues=list(reasons)+issues
    if not gate.get('passed') and not reasons:
        issues.insert(0,'transcript-mismatch')
    if not valid_similarity or similarity<.8:
        issues.append('line-similarity')
    if q.get('passed') is False and not issues:
        issues.append('whole-line-qa')
    return issues,[]


def fish(path,line,v):
    import fish_audio,fish_segments,fish_v10
    from emotion_tags import TAG_RUNGS,degrade
    from speech_engine import qa_audio
    from speech_readings import normalize_reading
    fish_audio.ensure_free_offer()
    fish_segments.AUDIO.mkdir(parents=True,exist_ok=True)
    seen={}
    attempts=[]
    best=None
    best_score=None
    custom=v['segments']!='auto' or v['pauses']!='auto'
    base=fish_request(v['tags'])
    baseline=fish_segments.plan(base)
    segmented=custom or fish_segments.needs_segments(base) or any(c in line['text'] for c in '…—―') or v.get('samplingExplicit')
    options=dict(temperature=v['temperature'],top_p=v['topP'],preserve_dynamics=v.get('preserveDynamics',False))
    for n,rung in enumerate(TAG_RUNGS):
        request=degrade(base,rung)
        planned=fish_plan(line,v,request,rung,baseline) if segmented else baseline
        signature=json.dumps(planned,ensure_ascii=False) if segmented else request
        if signature in seen:
            attempts.append(dict(rung=rung,request=request,duplicateOf=seen[signature]))
            continue
        if not planned:
            raise ValueError('没有可朗读文本')
        seen[signature]=rung
        if segmented:
            t=fish_candidate(line,request,v,options,planned)
        else:
            take_number=(int(v['seed'])+1)*16+n if 'seed' in v else n
            t=fish_v10.take({**line,'voiceCharacter':v['character'],'_autoRequest':normalize_reading(request,extended=True)},'auto',v['speed'],take_number)
            t['audit']=fish_v10.audit_take(t)
        issues=list(t['audit'].get('issues',[]))
        if not t['audit']['passed'] and not issues:
            issues.append('take-qa')
        parts=t.get('segments',[])
        qa={}
        advisory=[]
        # Segments and their inserted silence are audited separately, without
        # using Whisper word gaps as a proxy for the actual join.
        if segmented:
            for p in planned[:-1]:
                if '……' in p.get('why','') and p['gapAfter']<.2:
                    issues.append('ellipsis-without-pause')
        if segmented or not issues:
            reading=' '.join(normalize_reading(p['text'],extended=True) for p in planned)
            qa=qa_audio(t['file'],line['text'],reading)
            whole,advisory=fish_whole_issues(qa,parts,segmented and not issues)
            issues.extend(whole)
        issues=list(dict.fromkeys(issues))
        attempt=dict(rung=rung,request=request,file=t['file'],audit=t['audit'],qa=qa,
                     segments=parts,issues=issues,advisory=advisory)
        attempts.append(attempt)
        failed_segments=sum(not p['audit']['passed'] for p in parts)
        score=(len(issues),failed_segments,-(qa.get('similarity') or t['audit'].get('similarity') or 0))
        if best_score is None or score<best_score:
            best,best_score=attempt,score
        if not issues:
            break
    if not best['qa']:
        reading=' '.join(normalize_reading(p['text'],extended=True) for p in baseline)
        best['qa']=qa_audio(best['file'],line['text'],reading)
        whole,_=fish_whole_issues(best['qa'],[],False)
        best['issues']=list(dict.fromkeys([*best['issues'],*whole]))
    shutil.copyfile(fish_segments.AUDIO/best['file'],path)
    return dict(passed=not best['issues'],issues=best['issues'],wordTimes=best['qa'].get('wordTimes',[]),
                qa=best['qa'],audit=best['audit'],rung=best['rung'],attempts=attempts)


def irodori(path,line,v,channel):
    from speech_engine import IrodoriManager,irodori_request,irodori_routing,qa_audio,qa_passed,ensure_qa,AUDIO
    from speech_readings import normalize_reading
    ensure_qa()
    opts={k:v[k] for k in ('caption','cfg_scale_text','cfg_scale_speaker','cfg_scale_caption','num_steps','max_ref_seconds',
                            'decode_mode','context_kv_cache','duration_scale','no_ref') if k in v}
    opts.update(irodori_routing(v,line))
    opts.setdefault('duration_scale',1/v['speed'])
    refs=v.get('ref_wavs')
    if refs is None and not opts.get('no_ref'):
        refs=sorted((LIBRARY/'voices'/model.safe_id(v['character'])).glob('*.wav'))[:1]
        opts['use_voice_defaults']=True
    paths=[(ROOT/p).resolve() for p in (refs or ())]
    if any(not p.is_relative_to(LIBRARY.resolve()) or p.suffix.lower()!='.wav' or not p.is_file() for p in paths):
        raise ValueError('Irodori 参考必须为已入库的 WAV')
    if not opts.get('no_ref') and (paths or 'ref_wavs' in v):
        opts['ref_wavs']=[str(p) for p in paths]
    parts=segments(line,v)
    if not parts:
        raise ValueError('没有可朗读文本')
    for attempt in range(3):
        files=[]
        with channel('tts-irodori'):
            manager=IrodoriManager()
            try:
                manager.start()
                for i,p in enumerate(parts):
                    src=irodori_request(dict(id=line['id']+'-'+str(i),speaker=v['character'],input=normalize_reading(p['text'],extended=True),
                                             irodori=opts),int(v.get('seed',430000))+attempt+i,720)
                    files.append((AUDIO/src['file'],p['gapAfter']))
            finally:
                manager.stop()
        concatenate(path,files)
        # 每次自检有独立文件，失败样本不会变成缓存。
        name=audio_link(ROOT,hashlib.sha256(path.read_bytes()).hexdigest(),path).split('/')[-1]
        with channel('qa-whisper'):
            q=qa_audio(name,line['text'],' '.join(p['text'] for p in parts))
        if qa_passed(q):
            return dict(passed=True,qa=q,wordTimes=q.get('wordTimes',[]),round=attempt)
    raise ValueError('Irodori 三次自检均未通过')


def _copy_atomic(src,dst):
    dst.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dst.parent,prefix=dst.name+'.',suffix='.tmp',delete=False) as f:
        temp=Path(f.name)
    try:
        shutil.copyfile(src,temp)
        for attempt in range(12):
            try:
                os.replace(temp,dst)
                break
            except PermissionError:
                if attempt==11:
                    raise
                time.sleep(.02*(1+attempt))
    finally:
        temp.unlink(missing_ok=True)


def _ref_wav_hashes(v,root):
    root=Path(root)
    refs=v.get('ref_wavs')
    if refs is None and v.get('engine')=='irodori':
        local_dir=root/'library'/'voices'/model.safe_id(v['character'])
        voice_dir=local_dir if local_dir.is_dir() else LIBRARY/'voices'/model.safe_id(v['character'])
        refs=sorted(voice_dir.glob('*.wav'))[:1]
    hashes=[]
    for item in (refs or ()):
        cand=Path(item)
        resolved=None
        if cand.is_absolute():
            if cand.is_file():
                resolved=cand
        else:
            for base in (root,ROOT,LIBRARY):
                probe=(base/cand).resolve()
                if probe.is_file():
                    resolved=probe
                    break
        if resolved is not None:
            hashes.append(hashlib.sha256(resolved.read_bytes()).hexdigest())
        else:
            hashes.append({'missing':hashlib.sha256(str(item).encode('utf-8')).hexdigest()})
    return hashes


def reuse_signature(line,v,*,root=ROOT):
    """计算跨版本安全复用签名：覆盖引擎/模型、音色/参考WAV内容哈希、规范化最终文本、采样参数与切段方式。"""
    import fish_audio
    import fish_segments
    from speech_readings import normalize_reading

    engine=v['engine']
    character=v['character']
    if engine=='fish':
        resolved_model=v.get('model') or fish_audio.FISH_MODEL
    elif engine=='irodori':
        resolved_model=v.get('model') or CONFIG.get('irodori_model') or 'irodori-default'
    else:
        resolved_model=v.get('model') or engine

    voice_spec={'character':character,'refWavHashes':_ref_wav_hashes(v,root)}
    if engine=='fish' and not v.get('ref_wavs'):
        try:
            voice_spec['fishVoiceId']=fish_audio.voice_ids().get(character)
        except Exception:
            voice_spec['fishVoiceId']=None

    raw_text=line['text']
    raw_tags=v.get('tags',raw_text)
    norm_text=normalize_reading(raw_text,extended=True)
    norm_tags=normalize_reading(raw_tags,extended=True)
    prepare_fish=None
    fish_normalize=None
    if engine=='fish':
        try:
            import fish_pronunciation
            prepare_fish=fish_pronunciation.prepare_fish_text
            fish_normalize=fish_pronunciation.character_tts_profile(character).get('normalize')
        except Exception:
            prepare_fish=None

    seg_mode=v.get('segments','auto')
    pause_mode=v.get('pauses','auto')
    custom=seg_mode!='auto' or pause_mode!='auto'
    if engine=='fish':
        base_req=fish_request(norm_tags)
        segmented=bool(custom or fish_segments.needs_segments(base_req) or any(c in raw_text for c in '…—―') or v.get('samplingExplicit'))
        if custom:
            planned_raw=segments(line,{**v,'tags':norm_tags})
        else:
            planned_raw=fish_segments.plan(base_req)
        final_request=normalize_reading(base_req,extended=True)
    else:
        base_req=norm_tags
        segmented=True if engine=='irodori' else custom
        planned_raw=segments(line,{**v,'tags':norm_tags})
        final_request=norm_tags

    planned_segments=[]
    for p in planned_raw:
        piece_text=prepare_fish(p['text'],character) if prepare_fish else p['text']
        planned_segments.append({
            'text':normalize_reading(piece_text,extended=True),
            'tags':list(p.get('tags',[])),
            'gapAfter':float(p.get('gapAfter',0)),
        })

    params={
        'speed':float(v['speed']),
        'temperature':float(v.get('temperature',.8)),
        'topP':float(v.get('topP',.8)),
        'preserveDynamics':bool(v.get('preserveDynamics',False)),
        'whisper':bool(v.get('whisper',False)),
        'monologue':bool(v.get('monologue',False)),
        'samplingExplicit':bool(v.get('samplingExplicit',False)),
    }
    if engine=='irodori':
        from speech_engine import irodori_routing
        params['duration_scale']=float(v.get('duration_scale',1/v['speed']))
        if v.get('no_ref'):
            params['no_ref']=True
        route = irodori_routing(v,line)
        if route:
            params['voiceRouting']=route
    elif 'duration_scale' in v:
        params['duration_scale']=float(v['duration_scale'])
    if fish_normalize is not None:
        params['fishNormalize']=bool(fish_normalize)
    for k in _REUSE_PARAM_KEYS:
        if k in v:
            params[k]=v[k]

    payload={
        'version':1,
        'engine':engine,
        'model':resolved_model,
        'voice':voice_spec,
        'text':{
            'normalized':norm_text,
            'tagged':norm_tags,
            'request':final_request,
        },
        'params':params,
        'segmentation':{
            'rules':fish_segments.RULES,
            'segmented':segmented,
            'segments':seg_mode,
            'pauses':pause_mode,
            'planned':planned_segments,
        },
    }
    raw=json.dumps(payload,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def _ancestor_take_signature(anc_folder,anc_sb,anc_key,anc_audit,root):
    reuse_meta=model.read(anc_folder/'takes'/anc_key/'reuse.json',{})
    if isinstance(reuse_meta,dict) and isinstance(reuse_meta.get('reuseSignature'),str):
        return reuse_meta['reuseSignature']
    if isinstance(anc_audit,dict) and isinstance(anc_audit.get('reuseSignature'),str):
        return anc_audit['reuseSignature']
    if not isinstance(anc_sb,dict):
        return None
    from kbs.pipeline import graph
    from kbs.rules import resolve
    anc_state=model.read(anc_folder/'state.json',{})
    engines=anc_state.get('engines',{}) if isinstance(anc_state,dict) else {}
    for sc in anc_sb.get('scenes',[]):
        for b in sc.get('beats',[]):
            bid=b['id']
            eng=engines.get(bid)
            if graph.keys(anc_sb,sc,b,eng)['voice']==anc_key:
                anc_v=resolve.voice(anc_sb,b,eng)
                anc_v['samplingExplicit']=any(
                    k in b.get('voice',{}) or k in (anc_sb.get('cast',{}).get(b['speaker'],{}).get('voice') or {})
                    for k in ('temperature','topP')
                )
                anc_line=dict(id=bid,speaker=b['speaker'],text=b['sub']['ja'])
                try:
                    return reuse_signature(anc_line,anc_v,root=root)
                except Exception:
                    return None
    return None


def _match_take_dir(anc_folder,anc_sb,anc_key,signature,root):
    take_dir=anc_folder/'takes'/anc_key
    wav=take_dir/'audio.wav'
    audit_path=take_dir/'audit.json'
    if not wav.is_file() or wav.stat().st_size<=44 or not audit_path.is_file():
        return None
    audit=model.read(audit_path,{})
    if not isinstance(audit,dict) or audit.get('passed') is not True:
        return None
    anc_sig=_ancestor_take_signature(anc_folder,anc_sb,anc_key,audit,root)
    if anc_sig!=signature:
        return None
    return anc_key,wav,audit_path,audit


def _find_reusable_take(folder,key,signature,*,max_depth=MAX_REUSE_DEPTH):
    root=folder.parent.parent
    sb=model.read(folder/'storyboard.json',{})
    if not isinstance(sb,dict) or sb.get('voiceReuse',True) is False:
        return None
    seen={folder.name}
    current_id=sb.get('revisionOf')
    depth=0
    while isinstance(current_id,str) and current_id and depth<max_depth:
        try:
            anc_id=model.safe_id(current_id)
        except ValueError:
            break
        if anc_id in seen:
            break
        seen.add(anc_id)
        depth+=1
        anc_folder=model.directory(anc_id,root)
        anc_sb=model.read(anc_folder/'storyboard.json')
        matched=_match_take_dir(anc_folder,anc_sb,key,signature,root)
        if matched is not None:
            return (anc_id,*matched)
        takes_root=anc_folder/'takes'
        if takes_root.is_dir():
            for child in sorted(takes_root.iterdir()):
                if child.is_dir() and child.name!=key:
                    matched=_match_take_dir(anc_folder,anc_sb,child.name,signature,root)
                    if matched is not None:
                        return (anc_id,*matched)
        current_id=anc_sb.get('revisionOf') if isinstance(anc_sb,dict) else None
    return None


def take(folder,key,line,v,notify,*,reuse=True):
    root=folder.parent.parent
    dest=folder/'takes'/key
    dest.mkdir(parents=True,exist_ok=True)
    wav=dest/'audio.wav'
    engine=v['engine']
    channel=lambda name: acquire(root,name,notify)
    signature=reuse_signature(line,v,root=root)
    with model.mutex(dest/'.record.lock'):
        audit=model.read(dest/'audit.json',{})
        hit=bool((audit.get('passed') or engine=='fish' and audit.get('attempts')) and
                 wav.is_file() and wav.stat().st_size>44)
        allow_reuse=reuse and v.get('_voiceReuse',True) is not False
        if not hit and allow_reuse:
            reused=_find_reusable_take(folder,key,signature)
            if reused is not None:
                anc_id,anc_key,anc_wav,anc_audit_path,anc_audit=reused
                _copy_atomic(anc_wav,wav)
                _copy_atomic(anc_audit_path,dest/'audit.json')
                reused_from={'project':anc_id,'key':anc_key,'at':datetime.now(timezone.utc).isoformat()}
                model.write(dest/'reuse.json',{'reuseSignature':signature,'reusedFrom':reused_from})
                audit=anc_audit
                hit=True
                if callable(notify):
                    notify(f'复用自 {anc_id}')
        if not hit:
            with tempfile.TemporaryDirectory(dir=dest) as temp:
                path=Path(temp)/'audio.wav'
                if engine=='fake':
                    audit=fake(path,line,v)
                elif engine=='irodori':
                    audit=irodori(path,line,v,channel)
                elif engine=='fish':
                    with channel('tts-fish'),channel('qa-whisper'):
                        audit=fish(path,line,v)
                else:
                    raise ValueError('本句未启用配音')
                if not audit['passed'] and (engine!='fish' or not path.is_file()):
                    raise ValueError('录音自检未通过')
                # Legacy acoustic helpers return NumPy scalars. The v11 store
                # uses orjson and needs ordinary JSON numbers.
                audit=json.loads(json.dumps(audit,default=lambda scalar:scalar.item()))
                audit['reuseSignature']=signature
                os.replace(path,wav)
                model.write(dest/'audit.json',audit)
        url=audio_link(root,key,wav)
        with wave.open(str(wav),'rb') as audio:
            duration=audio.getnframes()/audio.getframerate()
        measured=dict(audio=url,audioPlayback=url,audioDuration=duration,audioProvider=engine,audioFingerprint=key,
                      audioVoiceCharacter=v['character'],speechSegments=[dict(start=0,end=duration,text=line['text'],
                      audio=url,timingWords=audit.get('wordTimes',[]))])
        if engine!='fake':
            from speech_engine import metadata
            measured.update(metadata(url))
        else:
            measured['envelope']=[0.0]
        if not audit['passed']:
            measured['voiceQA']=dict(issues=audit['issues'],rung=audit['rung'],takeKey=key)
        return measured,hit
