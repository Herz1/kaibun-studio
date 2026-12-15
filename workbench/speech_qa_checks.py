"""Japanese speech QA shared by the local HTTP server and the Kaggle worker."""
import difflib
import re
import threading
from faster_whisper import WhisperModel
from faster_whisper.audio import decode_audio
from faster_whisper.vad import get_speech_timestamps,VadOptions
import numpy as np
from pykakasi import kakasi
from speech_review import transcript_gate,QA_VERSION,internal_silence_gap,scripted_opening,written_throat_clear,qa_kana,qa_hallucination
from speech_readings import normalize_reading,comparison_numbers,synthesis_reading
from speech_acoustics import acoustic_intervals
reader=kakasi();lock=threading.Lock()
def whisper_model(which, cache, *, offline=False, model='small'):
    return WhisperModel(model, device=which, compute_type='int8' if which=='cpu' else 'float16',
                        cpu_threads=4, download_root=str(cache),
                        local_files_only=offline)


def reading_source(text):
    # 所有读音修正统一收口到 speech_readings.normalize_reading (源自 character_dictionary)
    return normalize_reading(text, extended=True)


def kana(text):
    return qa_kana(text, reader)


def check_audio(path, body, model, *, analyze=False):
    expected=body.get('text','')
    with lock:
     segments,_=model.transcribe(str(path),language='ja',beam_size=3,condition_on_previous_text=False,vad_filter=False,word_timestamps=True)
     segments=list(segments)
    number_kana=body.get('numberKana') is True
    spoken=lambda value: kana(synthesis_reading(value) if number_kana else value)
    text=''.join(s.text for s in segments).strip();a,b=spoken(body.get('expectedReading') or expected),spoken(text)
    scripted_hold=bool(re.search(r'[ー…][。！？!?」』\s]*$',body.get('expectedReading') or expected))
    if scripted_hold and b.startswith(a) and len(b)==len(a)+1 and b[-1] in 'あいうえお':b=b[:-1]
    words=[{'start':round(w.start,3),'end':round(w.end,3),'text':w.word} for s in segments for w in (s.words or [])]
    if analyze:
     gaps=[{'after':x['text'],'start':x['end'],'end':y['start'],'duration':round(y['start']-x['end'],3)} for x,y in zip(words,words[1:]) if y['start']-x['end']>=.18]
     return {'transcript':text,'wordTimes':words,'estimatedPauses':gaps,'method':'local Japanese ASR word timestamps; approximate pauses in the mixed reference video'}
    logprob=sum(s.avg_logprob for s in segments)/max(1,len(segments));compression=max([s.compression_ratio for s in segments] or [0])
    hallucination=qa_hallucination(expected,text)
    vocal=(bool(re.fullmatch(r'[うぅわあぁえぇおぉんっくすひぐふはー—…。、！？!?\s]+',expected)) and len(a)<=8 and len(a)>=2) or written_throat_clear(expected)
    gate=transcript_gate(a,b,logprob,compression,vocal);passed=gate['passed'] and not hallucination
    samples=decode_audio(str(path),sampling_rate=16000);peak=float(np.max(np.abs(samples))) if len(samples) else 0;clipped=float(np.mean(np.abs(samples)>=.999)) if len(samples) else 0
    rms=float(np.sqrt(np.mean(samples*samples))) if len(samples) else 0
    acoustic={'peak':round(peak,4),'rms':round(rms,5),'clippedFraction':round(clipped,6),'seconds':round(len(samples)/16000,3)}
    energy,_=acoustic_intervals(samples)
    acoustic['energySpeechSpanSeconds']=round(energy[-1]['end']-energy[0]['start'],3) if energy else 0
    acoustic['energyLeadingSeconds']=energy[0]['start'] if energy else None
    acoustic['energyTrailingSeconds']=round(len(samples)/16000-energy[-1]['end'],3) if energy else None
    if peak<.003 or rms<.0003:passed=False;gate['reasons'].append('silent-or-near-silent-output')
    if clipped>.01:passed=False;gate['reasons'].append('sustained-clipping')
    hum=[];sustained=[]
    if not vocal:
     for tag,i,j,k,l in difflib.SequenceMatcher(None,a,b).get_opcodes():
      extra=b[k:l]
      if tag=='insert' and len(extra)>=2 and set(extra)<=set('んうあおふえは') and extra not in a:hum.append({'type':'unwritten-vocal-insertion','text':extra})
     # Whisper writes a bare "…" token for a sound that is not a word (hum, moan, sigh). Not in the script -> reject.
     tokens=[w for w in words if not re.search(r'\w',w['text']) and w['end']-w['start']>=.2]
     words=[w for w in words if re.search(r'\w',w['text'])]
     for w in tokens:
      after=not words or w['start']>=words[-1]['end']-.05
      hum.append({'type':'trailing-hum' if after else 'internal-vocal','start':round(w['start'],3),'end':round(w['end'],3),'token':w['text'],'reason':'ASR heard a non-word vocal sound here'})
     if words and not any(h.get('token') and h['type']=='trailing-hum' for h in hum):
      voiced=get_speech_timestamps(samples,VadOptions(threshold=.6,min_speech_duration_ms=100,min_silence_duration_ms=160,speech_pad_ms=0),sampling_rate=16000)
      if voiced:
       # Whisper can squeeze a long final token into a few hundred ms; nobody speaks faster than ~12 mora/s,
       # so the last word really ends no earlier than start + 0.085 s per kana.
       last_end=max(words[-1]['end'],words[-1]['start']+.085*len(kana(words[-1]['text'])))
       spans=[('leading-hum',voiced[0]['start']/16000,words[0]['start'],.38),('trailing-hum',last_end,voiced[-1]['end']/16000,.48)]
       for label,start,end,minimum in spans:
        if label=='leading-hum' and scripted_opening(expected):continue
        if end-start<minimum:continue
        wave=samples[max(0,int(start*16000)):int(end*16000)]
        if len(wave)<100:continue
        energy=np.abs(np.fft.rfft(wave*np.hanning(len(wave))))**2;freq=np.fft.rfftfreq(len(wave),1/16000);ratio=float(energy[(freq>=70)&(freq<=700)].sum()/max(1e-12,energy[(freq>=70)&(freq<=5000)].sum()))
        if ratio>.68:
         frames=samples[max(0,int((start-.12)*16000)):int(end*16000)];frame_rms=[float(np.sqrt(np.mean(frames[i:i+320]**2))) for i in range(0,len(frames)-319,320)];longest_gap=internal_silence_gap(frame_rms,max(.002,rms*.1))
         info={'type':label,'start':round(start,3),'end':round(end,3),'lowFrequencyRatio':round(ratio,3),'longestSilentGap':round(longest_gap,3)}
         if label=='trailing-hum' and scripted_hold and end-start<=1.4 and longest_gap<.08 and gate['passed']:sustained.append({**info,'reason':'continuous written vowel/ellipsis ending; no new vocal onset'})
         else:hum.append(info)
    passed=passed and not hum
    return {'passed':passed,'version':QA_VERSION,'vocalTokenCheck':True,'expected':expected,'expectedReading':body.get('expectedReading') or expected,'transcript':text,'similarity':gate['similarity'],'transcriptGate':gate,'acoustic':acoustic,'avgLogprob':round(logprob,3),'compressionRatio':round(compression,3),'explicitVocal':vocal,'unexpectedVocalizations':hum,'scriptedSustainedEndings':sustained,'wordTimes':words,'method':'local Japanese ASR, reviewed reading, word timestamps, clipping, VAD, separate vocal onsets and voiced-hum screening; not human listening',**({'numberKana':True} if number_kana else {})}
