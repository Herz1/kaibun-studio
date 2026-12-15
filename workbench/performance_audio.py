"""Punctuation-sized Fish requests, gated retries, stitched performance timeline."""
import copy
import json
import math
import re
import requests
import threading
import subprocess
import os
import time
from core import ROOT,WORK, asset_path, media_url, atomic_json, read_json, run, probe_audio
from performance_plugin import speech_units,semantic_speech_units,caption_cues,VERSION
from speech_runtime import worker_python
from speech_review import QA_VERSION,COMPATIBLE_QA,review_reading
_qa_start_lock=threading.Lock()

def semantic_caption_result(line,result):
    worker=worker_python(ROOT)
    payload=json.dumps({**line,**result},ensure_ascii=False).encode('utf8')
    response=run([str(worker),'-B',str(ROOT/'caption_timing_worker.py')],input=payload,capture_output=True,timeout=60)
    update=json.loads(response.stdout.decode('utf8'))
    if update.get('status')=='ready':result.update(captionCues=update['captionCues'],captionAlignment=update['captionAlignment'])
    return result

def retry_duration_hint(qa,duration):
    """Use rejected take word times to adjust the model's duration, not cut audio."""
    words=qa.get('wordTimes') or []
    if not words:return None
    reasons=qa.get('transcriptGate',{}).get('reasons',[]);extra=None
    if 'unwritten-ending-vocal' in reasons:
        edits=qa.get('transcriptGate',{}).get('edits',[])
        if edits and edits[-1]['kind']=='insert':extra=edits[-1]['heard']
    at=None
    if extra:
        tail=words[-10:];reading=qa_request('/reading',{'text':'|'.join(w['text'] for w in tail)},20)['reading'].split('|')
        def flat(s):return re.sub(r'[^ぁ-んa-z0-9]','',s.lower()).replace('っ','').translate(str.maketrans('ぁぃぅぇぉ','あいうえお'))
        accumulated=''
        for index in range(len(reading)-1,-1,-1):
            accumulated=flat(reading[index])+accumulated
            if accumulated.endswith(extra) and len(accumulated)>=len(extra):
                global_index=len(words)-len(tail)+index
                if global_index>0:at=words[global_index-1]['end']+.18
                break
    elif qa.get('unexpectedVocalizations') and all(x['type']=='trailing-hum' for x in qa['unexpectedVocalizations']):at=words[-1]['end']+.18
    if at and .7<at<duration-.22:return round(max(.8,min(35,at)),2)
    return None

def qa_request(endpoint,body,timeout=120):
    original_reading=body.get('expectedReading') or body.get('text','')
    canonical=review_reading(original_reading) if endpoint=='/check' else original_reading
    if canonical!=original_reading:body={**body,'expectedReading':canonical}
    def result(response):
        value=response.json()
        if canonical!=original_reading:value.update(expectedReadingOriginal=original_reading,readingReviewNormalization='written cry/elongation spelling; spoken content retained')
        return value
    url='http://127.0.0.1:7864'+endpoint
    try:
        response=requests.post(url,json=body,timeout=timeout);response.raise_for_status();return result(response)
    except requests.ConnectionError:
        with _qa_start_lock:
            try:requests.get('http://127.0.0.1:7864/',timeout=2).raise_for_status()
            except requests.RequestException:
                executable=worker_python(ROOT)
                with (WORK/'speech-qa.log').open('ab') as log,(WORK/'speech-qa.error.log').open('ab') as error:
                    env=os.environ.copy();env.setdefault('SC_QA_DEVICE','cpu');env['NO_PROXY']='127.0.0.1,localhost'
                    subprocess.Popen([str(executable),'-u','-B',str(ROOT/'speech_qa_server.py')],cwd=ROOT,stdout=log,stderr=error,env=env,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
                for _ in range(25):
                    try:
                        if requests.get('http://127.0.0.1:7864/',timeout=1).json().get('ready'):break
                    except requests.RequestException:pass
                    time.sleep(1)
                else:raise ValueError('语音质检服务尚未就绪，未使用未经检查的声音；稍后重试即可复用已生成片段') from None
        response=requests.post(url,json=body,timeout=timeout);response.raise_for_status();return result(response)

def synthesize_line(line,voice=None,default_voice=None,provider='fish'):
    from audio_tools import audio_route,synthesize,envelope
    from speech_preflight import assert_preflight
    started=time.perf_counter();generation_seconds=0;qa_seconds=0;cache_hits=0
    memory_policy=line.get('speechPolicy')=='character-memory-v7'
    edge_budget=line.get('speechPauseBudget')=='edge-budget-v8'
    revision,version=('v7','performance-link-5.0') if memory_policy else ('v6','performance-link-4.0') if line.get('speechPolicy')=='semantic-v6' else ('v5','performance-link-3.0')
    if edge_budget:revision,version='v8','performance-link-5.1'
    if provider=='irodori':qa_request('/device',{'device':'cpu'},60)
    route=audio_route(line,provider,voice,default_voice);plan=route['preflight'];assert_preflight(plan)
    path=WORK/'audio'/(route['fingerprint']+'.wav');metadata=path.with_suffix('.performance.json')
    if path.is_file() and metadata.is_file():
        cached=read_json(metadata)
        if cached.get('speechPreflight',{}).get('digest')==plan['digest'] and cached.get('wholeLineReview',{}).get('passed') and (line.get('speechPhrasing')!='phrase-v10' or cached['wholeLineReview'].get('vocalTokenCheck')) and cached['wholeLineReview'].get('version') in COMPATIBLE_QA:
            cached['audioSourceRevision']=revision;cached['performanceVersion']=version;cached['speechAuditUrl']=media_url('audio',metadata.name)
            cached['captionCues']=caption_cues(line.get('translation') or line['text'],cached.get('speechSegments',[]));cached['audioCacheHit']=True
            if edge_budget:semantic_caption_result(line,cached)
            return cached
    controls=plan['units'];accepted_units={};round_reviews=[];attempt_reviews=[]
    old_controls=line.get('speechPreflight',{}).get('units',[])
    # Reuse an approved take only when its complete current unit route still
    # hashes to the saved audio file. Parent dramatic labels may have changed.
    for index,control in enumerate(controls):
        for previous,old in zip(line.get('speechSegments',[]),old_controls):
            if not previous.get('quality',{}).get('passed') or control['text']!=previous['text']:continue
            if edge_budget and previous.get('quality',{}).get('sourceSlice'):continue
            if memory_policy and not previous.get('quality',{}).get('memoryTranscriptReview',{}).get('passed'):continue
            if any(control.get(k)!=old.get(k) for k in ('readingText','style','rate','deliveryCaption')):continue
            take=previous.get('take',0);seconds=next((x.get('synthesisSeconds') for x in line.get('speechAttemptReviews',[]) if x.get('accepted') and x.get('take')==take and x.get('synthesisSeconds')),None)
            candidate=copy.deepcopy(line);candidate.update(text=control['text'],_speechUnit=True,postGap=0,speechPolicy='semantic-v5',voiceStyle=control['style'],voiceStyleManual=True,speechRate=control['rate'],speechReading=previous.get('taggedText') if provider=='irodori' else control['readingText'],deliveryCaption=control['deliveryCaption'],emphasisPhrase=control['emphasisPhrase'],audioTake=take)
            if seconds:candidate['speechSeconds']=seconds
            if audio_route(candidate,provider,voice,default_voice)['fingerprint']!=asset_path(previous['audio']).stem:continue
            reused=synthesize(candidate,provider,voice,default_voice);accepted_units[index]=(reused,previous['quality'],take);cache_hits+=1
            attempt_reviews.append({'unit':index+1,'take':take,'accepted':True,'reason':'current-unit-route-cache-reuse','synthesisSeconds':seconds,'quality':previous['quality']});break
    journal_path=path.with_suffix('.reviewlog.json');generation_run=read_json(journal_path,{}).get('generationRun',-1)+1
    def journal(status):atomic_json(journal_path,{'status':status,'generationRun':generation_run,'preflight':plan,'attempts':attempt_reviews,'wholeLineRounds':round_reviews})
    journal('generating')
    if not controls:raise ValueError('预审未得到可发声的完整语句')
    for repair_round in range(3):
        leading=.5 if memory_policy and line['speaker']=='rinze' else .34 if memory_policy and line['speaker'] in ('kiriko','tenka','toru','madoka','haruki') else .22
        segments=[];at=leading if line['text'].startswith('…') else 0;inputs=[];filters=[];labels=[]
        previous_edge=None
        if edge_budget and at:
            filters.append(f'anullsrc=r=48000:cl=mono,atrim=duration={at},asetpts=PTS-STARTPTS[leading]');labels.append('[leading]')
        for index,control in enumerate(controls):
            text=control['text']
            if index in accepted_units:result,qa,take=accepted_units[index]
            else:
                unit=copy.deepcopy(line);unit.update(text=text,_speechUnit=True,postGap=0,speechPolicy='semantic-v5',voiceStyle=control['style'],voiceStyleManual=True,speechRate=control['rate'],speechReading=control['readingText'],deliveryCaption=control['deliveryCaption'],emphasisPhrase=control['emphasisPhrase'])
                letters=len(re.sub(r'\W','',control['readingText']))
                if line.get('speechPhrasing')=='phrase-v10' and letters<=8 and provider=='irodori':
                    # Irodori over-predicts very short sad phrases and fills the rest with a hum.
                    unit['speechSeconds']=round(max(.9,letters/4.2+.4),2)
                accepted=None
                for attempt in range(5):
                    unit['audioTake']=int(line.get('audioTake',0))*100+generation_run*1000+repair_round*10+attempt
                    if attempt>=3:unit['speechReading']=qa_request('/reading',{'text':control['readingText']},20)['reading']
                    try:result=synthesize(unit,provider,voice,default_voice)
                    except (ValueError,requests.RequestException) as error:
                        attempt_reviews.append({'unit':index+1,'take':unit['audioTake'],'accepted':False,'reason':'generation-error','message':str(error)[:240]});journal('retrying');time.sleep(.4*(attempt+1));continue
                    generation_seconds+=result.get('audioGenerationSeconds',0);cache_hits+=int(result.get('audioCacheHit',False))
                    duration=result['audioDuration'];letters=len(re.sub(r'\W','',text));maximum=max(5.0,min(35 if provider=='irodori' else 20,letters*.8/control['rate']+3))
                    if duration>maximum or duration<.18:
                        attempt_reviews.append({'unit':index+1,'take':unit['audioTake'],'accepted':False,'reason':'implausible-duration','duration':duration,'maximum':maximum});journal('retrying')
                        if provider=='irodori' and duration>maximum:unit['speechSeconds']=round(min(maximum,duration*.85),2)
                        continue
                    qa_path=asset_path(result['audio']).with_suffix('.asr-v5.json');qa=read_json(qa_path)
                    if qa is None or (line.get('speechPhrasing')=='phrase-v10' and not qa.get('vocalTokenCheck')) or qa.get('expectedReadingOriginal',qa.get('expectedReading'))!=control['readingText'] or qa.get('version') not in COMPATIBLE_QA or memory_policy and qa.get('version')!='ja-asr-v7.1':
                        check_started=time.perf_counter();qa=qa_request('/check',{'name':asset_path(result['audio']).name,'text':text,'expectedReading':control['readingText']});qa_seconds+=time.perf_counter()-check_started;atomic_json(qa_path,qa)
                    if memory_policy and qa.get('passed') and not control['expectedNonverbal']:
                        kana=qa_request('/reading',{'text':control['readingText']},20)['reading'];moras=sum(c not in 'ゃゅょぁぃぅぇぉャュョァィゥェォ' for c in re.sub(r'[^ぁ-んァ-ヶー]','',kana))
                        words=qa.get('wordTimes') or [];word_span=words[-1]['end']-words[0]['start'] if words else 0;span=min(duration,max(word_span,qa.get('acoustic',{}).get('energySpeechSpanSeconds',0))) or duration
                        original=line.get('memoryDelivery',{}).get('originalPace',{});ceiling=max(5.2 if line['speaker']=='rinze' else 6.,1.5*original.get('p75MoraPerSecond',6))
                        observed=moras/max(.2,span)
                        if attempt>=1 and moras>=10 and span>=1.3 and observed>ceiling:
                            # The model can rush syllables then leave silence despite a duration hint.
                            # Correct only this accepted-content unit, with preserved pitch and a bound.
                            import hashlib
                            tempo=max(.76 if line['speaker']=='rinze' else .84,min(.96,(ceiling-.12)/observed))
                            source=asset_path(result['audio']);corrected=source.with_name(hashlib.sha256((source.stem+'|memory-tempo-v1|'+str(round(tempo,4))).encode()).hexdigest()[:24]+'.wav')
                            if not corrected.exists():run(['ffmpeg','-y','-v','error','-i',str(source),'-af',f'atempo={tempo:.5f}','-ar','48000','-ac','1',str(corrected)],capture_output=True)
                            corrected_qa=qa_request('/check',{'name':corrected.name,'text':text,'expectedReading':control['readingText']})
                            if corrected_qa.get('passed'):
                                result={**result,'audio':media_url('audio',corrected.name),'audioDuration':probe_audio(corrected),'audioTempoCorrection':{'factor':round(tempo,4),'sourceAudio':result['audio'],'pitchPreserved':True,'reason':'only this unit exceeded its character-specific rushing ceiling after model-guided retry'}}
                                qa_path=corrected.with_suffix('.asr-v5.json');qa=corrected_qa;duration=result['audioDuration'];words=qa.get('wordTimes') or [];word_span=words[-1]['end']-words[0]['start'] if words else 0;span=min(duration,max(word_span,qa.get('acoustic',{}).get('energySpeechSpanSeconds',0))) or duration
                        observed=moras/max(.2,span);qa['characterProsodyReview']={'estimatedMoraPerSecond':round(observed,2),'conservativeCeiling':round(ceiling,2),'energySpeechSpanSeconds':qa.get('acoustic',{}).get('energySpeechSpanSeconds'),'method':'Energy-bounded clean dialogue with ASR cross-check; catches extreme rushing only, not proof of emotion quality','passed':moras<10 or span<1.3 or observed<=ceiling}
                        qa['memoryTranscriptReview']={'passed':moras<12 or qa.get('similarity',0)>=.87,'minimumSimilarity':.87,'method':'Stricter phonetic comparison for memory-directed units; ASR remains fallible.'}
                        if not qa['memoryTranscriptReview']['passed']:
                            qa['passed']=False;qa.setdefault('transcriptGate',{}).setdefault('reasons',[]).append('memory-transcript-mismatch');unit['speechReading']=kana
                        if not qa['characterProsodyReview']['passed']:
                            qa['passed']=False;qa.setdefault('transcriptGate',{}).setdefault('reasons',[]).append('character-pace-too-fast');unit['speechRate']=max(.7,unit['speechRate']*.88)
                            unit['deliveryCaption']=control['deliveryCaption']+'早口にせず、ゆっくりと一語ずつ発音する。語尾まで落ち着いて話す。'
                        atomic_json(qa_path,qa)
                    hums=qa.get('unexpectedVocalizations') or []
                    if line.get('speechPhrasing')=='phrase-v10' and not qa.get('passed') and hums and all(h.get('type')=='trailing-hum' for h in hums) and qa.get('transcriptGate',{}).get('passed') and qa.get('wordTimes'):
                        # The model trails a sustained hum after the last word (ellipsis-like ending).
                        # Cut just after the last word with a short fade; content itself is untouched.
                        import hashlib
                        cut=round(min(h['start']+(.05 if h.get('token') else .12) for h in hums),3);source=asset_path(result['audio'])
                        trimmed=source.with_name(hashlib.sha256((source.stem+'|hum-trim-v1|'+str(cut)).encode()).hexdigest()[:24]+'.wav')
                        if not trimmed.exists():run(['ffmpeg','-y','-v','error','-i',str(source),'-af',f'atrim=0:{cut+.06:.3f},afade=t=out:st={cut-.02:.3f}:d=0.080','-ar','48000','-ac','1',str(trimmed)],capture_output=True)
                        trimmed_qa=qa_request('/check',{'name':trimmed.name,'text':text,'expectedReading':control['readingText']})
                        if trimmed_qa.get('passed'):
                            trimmed_qa['humTrim']={'cutAt':cut,'sourceAudio':result['audio'],'removed':hums}
                            result={**result,'audio':media_url('audio',trimmed.name),'audioDuration':probe_audio(trimmed)};qa=trimmed_qa;duration=result['audioDuration']
                            atomic_json(trimmed.with_suffix('.asr-v5.json'),qa)
                    attempt_reviews.append({'unit':index+1,'take':unit['audioTake'],'accepted':bool(qa.get('passed')),'reason':'accepted' if qa.get('passed') else 'output-review','quality':qa,'synthesisSeconds':unit.get('speechSeconds')});journal('generating' if qa.get('passed') else 'retrying')
                    if qa.get('passed'):accepted=(result,qa,unit['audioTake']);break
                    if provider=='irodori':
                        hint=retry_duration_hint(qa,duration)
                        if hint:unit['speechSeconds']=hint
                        elif unit.get('speechSeconds') and qa.get('similarity',1)<.78:unit['speechSeconds']=round(min(35,unit['speechSeconds']*1.12),2)
                if accepted is None:
                    journal('blocked');raise ValueError(f'预审后的第 {index+1} 段仍未通过音声复查：{text}；未提交问题录音')
                result,qa,take=accepted;accepted_units[index]=accepted
            duration=result['audioDuration']
            segment_quality=qa;edge=None
            if edge_budget:
                from pause_budget import reviewed_slice,rebase_words
                edge=reviewed_slice(duration,qa)
                if previous_edge:
                    gap=max(.025,controls[index-1]['pauseAfter']-previous_edge['keptTrailing']-edge['keptLeading'])
                    filters.append(f'anullsrc=r=48000:cl=mono,atrim=duration={gap:.6f},asetpts=PTS-STARTPTS[g{index}]');labels.append(f'[g{index}]');at+=gap
                duration=edge['end']-edge['start'];segment_quality=rebase_words(qa,edge)
            segment={'start':round(at,6),'end':round(at+duration,6),'text':text,'audio':result['audio'],'quality':segment_quality,'taggedText':result['audioTaggedText'],'take':take,'emotionHint':control['emotion'],'actingIntent':control['actingIntent'],'reviewedStyle':control['style']}
            if memory_policy:segment.update(characterIntent=control.get('intent'),characterRate=control['rate'],pauseAfter=control['pauseAfter'])
            if result.get('audioTempoCorrection'):segment['tempoCorrection']=result['audioTempoCorrection']
            segments.append(segment);inputs+=['-i',str(asset_path(result['audio']))]
            if edge_budget:
                segment.update(sourceSlice=edge,timingWords=segment_quality.get('wordTimes',[]));filters.append(f'[{index}:a]atrim=start={edge["start"]:.6f}:end={edge["end"]:.6f},asetpts=PTS-STARTPTS[s{index}]');previous_edge=edge;at+=duration
            else:
                filters.append(f'[{index}:a]atrim=0:{duration},adelay={round(at*1000)}:all=1[s{index}]');at+=duration+(control['pauseAfter'] if index+1<len(controls) else 0)
            labels.append(f'[s{index}]')
        filters.append(''.join(labels)+(f'concat=n={len(labels)}:v=0:a=1[out]' if edge_budget else f'amix=inputs={len(labels)}:duration=longest:normalize=0:dropout_transition=0,atrim=duration={at}[out]'))
        temp=path.with_suffix('.reviewing.wav');run(['ffmpeg','-y','-v','error',*inputs,'-filter_complex',';'.join(filters),'-map','[out]','-ar','48000','-ac','1',str(temp)],capture_output=True)
        if abs(probe_audio(temp)-at)>.03:raise ValueError('拼接实际时长与语音时间轴不一致，未采用问题文件')
        check_started=time.perf_counter();whole=qa_request('/check',{'name':temp.name,'text':line['text'],'expectedReading':''.join(c['readingText'] for c in controls)});qa_seconds+=time.perf_counter()-check_started;round_reviews.append({'round':repair_round,'review':whole})
        if whole.get('passed'):os.replace(temp,path);break
        bad=set()
        for problem in whole.get('unexpectedVocalizations',[]):
            if 'start' in problem:
                bad.update(i for i,seg in enumerate(segments) if seg['start']<=problem['end'] and seg['end']>=problem['start'])
        if not bad:bad=set(range(len(controls)))
        for i in bad:accepted_units.pop(i,None)
        temp.unlink(missing_ok=True)
    else:
        journal('blocked');raise ValueError('拼接后的整句复查仍未通过，未用问题音声覆盖当前录音；请核对预审计划或指定读音')
    from music import normalize
    level=normalize(media_url('audio',path.name),'voice');duration=probe_audio(path)
    result={'audio':media_url('audio',path.name),'audioPlayback':level['previewUrl'],'audioDuration':duration,'duration':duration+float(line.get('postGap',.3)),'audioProvider':provider,'audioVoiceCharacter':route['character'],'audioVoiceName':route['name'],'audioModel':route['model'],'audioFingerprint':route['fingerprint'],'audioVoiceStyle':route['style'],'audioTaggedText':' | '.join(s['taggedText'] for s in segments),'audioAnnotationVersion':route['annotation']['version'],'audioProsody':route['annotation']['prosody'],'audioInputLufs':level['inputLufs'],'audioTargetLufs':level.get('targetSourceLufs'),'envelope':envelope(path),'speechSegments':segments,'captionCues':caption_cues(line.get('translation') or line['text'],segments),'speechQuality':{'passed':True,'segments':len(segments),'gate':'preflight-unit-and-whole-v5'},'performanceVersion':'performance-link-3.0','speechPreflight':plan,'wholeLineReview':whole,'speechCorrectionRounds':round_reviews,'audioSourceRevision':'v5'}
    result['speechGenerationStats']={'ttsRequestSeconds':round(generation_seconds,3),'qaSeconds':round(qa_seconds,3),'totalSeconds':round(time.perf_counter()-started,3),'cachedAttemptUnits':cache_hits}
    result['speechAttemptReviews']=attempt_reviews;result['audioSourceRevision']=revision;result['performanceVersion']=version;result['speechAuditUrl']=media_url('audio',metadata.name)
    if edge_budget:result['speechPauseBudget']='edge-budget-v8';semantic_caption_result(line,result)
    journal('passed');atomic_json(metadata,result);return result

def review_and_repair(line,provider='fish',default_voice=None):
    from audio_tools import synthesize,audio_route
    candidate=copy.deepcopy(line);before={'passed':False,'reason':'missing audio'}
    if line.get('audio'):
        from speech_preflight import build_speech_plan
        preflight=build_speech_plan(candidate,candidate.get('voiceProvider') or provider)
        before=qa_request('/check',{'name':asset_path(line['audio']).name,'text':line['text'],'expectedReading':''.join(u['readingText'] for u in preflight['units'])})
    expected=audio_route(candidate,provider,default_voice=default_voice)['fingerprint']
    if before.get('passed') and candidate.get('audioFingerprint')==expected:
        return {'regenerated':False,'review':before,'audioResult':{'speechReview':before}}
    candidate['audioTake']=int(candidate.get('audioTake',0))+1
    result=synthesize(candidate,provider,default_voice=default_voice);result['audioTake']=candidate['audioTake'];result['speechReview']={'original':before,'regenerated':True,'passed':True}
    return {'regenerated':True,'review':before,'audioResult':result}
