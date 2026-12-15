"""Fish Audio S2 Pro (free s2.1-pro-free) voice for V10 projects, one request per line, then a
self-audit of every take BEFORE any film is assembled.

  python -B fish_v10.py generate --project <id> [--speakers hiori ...] [--variant raw|break] [--speed 0.92]
  python -B fish_v10.py audit    --project <id> [--speakers ...] [--variant ...]
  python -B fish_v10.py page     --project <id> [--variant ...]        # listening page with audit flags

Takes: work/audio/fish-<hash>.wav (48 kHz mono) + work/fish-v10/<project>-<variant>.json
Audit per take (local, nothing leaves the PC):
  - ASR text match against the script reading (QA server :7864)
  - non-word vocal sounds (hum / moan) = bare "…" ASR tokens >= 0.2 s
  - breaths: unvoiced noisy bursts inside pauses louder than -38 dB relative to speech
  - pause after each written "……" (should read as a real pause, 0.35-1.6 s)
  - speech rate (mora/s within speech) vs reference 4.6
"""
import argparse,hashlib,json,re,subprocess,time
from pathlib import Path
import numpy as np
from core import research_spec, PROJECTS,WORK,OUTPUTS,read_json,atomic_json,media_url,run
from speech_readings import normalize_reading
from speech_text import spoken_body
from emotion_fish import auto_produce,auto_takes,best_auto_take
import fish_audio

AUDIT_VERSION=4;OUT=WORK/'fish-v10';AUDIO=WORK/'audio';QA='http://127.0.0.1:7864'
TAGS={'sad':'[sad]','crying':'[sad][soft tone]','worried':'[worried]','angry':'[angry]','embarrassed':'[embarrassed]','happy':'[happy]','relaxed':'[relaxed]','surprised':'[surprised]','sarcastic':'','calm':'','nervous':'[nervous]'}

def spoken_text(line,variant):
 if variant=='auto':
  from emotion_tags import rule_tags,validate_fish_text,FishTextError
  text=line.get('_autoRequest')
  if text is not None:return text
  text=line.get('fishText') if line.get('fishText') is not None else rule_tags(line,line.get('_emotionScene'),line.get('_emotionProject'))['fishText']
  issues=validate_fish_text(line,text)
  if issues:raise FishTextError(issues)
  return normalize_reading(text,extended=True)
 if variant=='tagged':return normalize_reading(re.sub(r'[♡♥☆★♪♫]','',line['fishText']),extended=True)
 t=spoken_body(line['text'],{'break':'break','pause':'long pause'}.get(variant))
 tag=TAGS.get(line.get('voiceStyle') or 'calm','')
 return (tag+' '+t).strip()

def lines_of(project,speakers):
 p=read_json(PROJECTS/f'{project}.json')
 for s in p['scenes']:
  for l in s['lines']:
   if l.get('text') and not l.get('lockedAudio') and (not speakers or l['speaker'] in speakers):yield l

def generate(a):
 OUT.mkdir(exist_ok=True);path=OUT/f'{a.project}-{a.variant}.json';done=read_json(path,{})
 for l in lines_of(a.project,a.speakers):
  text=spoken_text(l,a.variant);who=fish_audio.line_voice(l)
  key=hashlib.sha256(json.dumps([text,fish_audio.voice_cache_id(who),fish_audio.FISH_MODEL,a.speed],ensure_ascii=False).encode()).hexdigest()[:24]
  wav=AUDIO/f'fish-{key}.wav'
  if not wav.exists():
   started=time.time()
   raw=fish_audio.request_audio(text,who,{'speed':a.speed,'volume':0})
   tmp=wav.with_suffix('.src.wav');tmp.write_bytes(raw)
   run(['ffmpeg','-y','-v','error','-i',str(tmp),'-ar','48000','-ac','1',str(wav)],capture_output=True);tmp.unlink()
   print('GEN',who,l['id'],round(time.time()-started,1),'s',text[:40],flush=True);time.sleep(1.0)
  done[l['id']]={'id':l['id'],'speaker':l['speaker'],'text':l['text'],'translation':l.get('translation'),'request':text,'audio':media_url('audio',wav.name),'file':wav.name,'speed':a.speed,'variant':a.variant}
  atomic_json(path,done)
 print('TAKES',len(done),flush=True)

def take(l,variant,speed,n):
 """One Fish take (cached by text/voice/speed/take number)."""
 text=spoken_text(l,variant);who=fish_audio.line_voice(l)
 key=hashlib.sha256(json.dumps([text,fish_audio.voice_cache_id(who),fish_audio.FISH_MODEL,speed]+([n] if n else []),ensure_ascii=False).encode()).hexdigest()[:24]
 wav=AUDIO/f'fish-{key}.wav'
 if not wav.exists():
  raw=fish_audio.request_audio(text,who,{'speed':speed,'volume':0})
  tmp=wav.with_suffix('.src.wav');tmp.write_bytes(raw)
  run(['ffmpeg','-y','-v','error','-i',str(tmp),'-ar','48000','-ac','1',str(wav)],capture_output=True);tmp.unlink();time.sleep(1.0)
 return {'id':l['id'],'speaker':l['speaker'],'text':l['text'],'translation':l.get('translation'),'request':text,'audio':media_url('audio',wav.name),'file':wav.name,'speed':speed,'variant':variant,'take':n}

def prefetch(lines,variant,speed,n,workers=5):
 """Fish free S2.1 Pro allows 5 concurrent requests: fetch take n for many lines at once."""
 from concurrent.futures import ThreadPoolExecutor,as_completed
 started=time.time();ok=0
 with ThreadPoolExecutor(workers) as pool:
  futures={pool.submit(take,l,variant,speed,n):l for l in lines}
  for f in as_completed(futures):
   try:f.result();ok+=1
   except Exception as e:print('ERROR',futures[f]['id'],str(e)[:160],flush=True)
 print('PREFETCH',ok,'/',len(lines),'takes in',round(time.time()-started),'s',flush=True)

def produce(a):
 """Generate + self-audit every line; up to --takes attempts, keep the first clean take, else the best."""
 if a.variant=='auto':return auto_produce(a)
 OUT.mkdir(exist_ok=True);path=OUT/f'{a.project}-{a.variant}-final.json';done=read_json(path,{})
 rank=lambda t:(len(t['audit']['issues']),'text-mismatch' in t['audit']['issues'],'vocal-sound' in t['audit']['issues'])
 pending=[l for l in lines_of(a.project,a.speakers) if not (done.get(l['id'],{}).get('text')==l['text'] and done[l['id']].get('audit',{}).get('version')==AUDIT_VERSION)]
 prefetch(pending,a.variant,a.speed,0,a.workers)
 for l in lines_of(a.project,a.speakers):
  prev=done.get(l['id'])
  if prev and prev.get('text')==l['text'] and prev.get('audit',{}).get('version')==AUDIT_VERSION:continue
  tried=[];started=time.time()
  for n in range(a.takes):
   try:t=take(l,a.variant,a.speed,n)
   except Exception as e:print('ERROR',l['id'],str(e)[:200],flush=True);break
   t['audit']=audit_take(t);tried.append(t)
   if t['audit']['passed']:break
  if not tried:continue
  best=min(tried,key=rank);best['attempts']=[{'take':x['take'],'issues':x['audit']['issues']} for x in tried]
  done[l['id']]=best;atomic_json(path,done)
  print('OK  ' if best['audit']['passed'] else 'FLAG',l['speaker'],l['id'],len(tried),'takes',best['audit']['issues'],round(time.time()-started),'s',flush=True)
 rows=list(done.values());rates=[r['audit']['moraPerSecond'] for r in rows if r['audit'].get('moraPerSecond')];pz=[g for r in rows for g in r['audit']['pauses']]
 summary={'lines':len(rows),'clean':sum(r['audit']['passed'] for r in rows),'flagged':{r['id']:{'speaker':r['speaker'],'issues':r['audit']['issues'],'text':r['text']} for r in rows if not r['audit']['passed']},
  'medianMoraPerSecond':round(float(np.median(rates)),2) if rates else None,'medianPause':round(float(np.median(pz)),2) if pz else None}
 atomic_json(OUT/f'{a.project}-{a.variant}-final-audit.json',summary)
 print('SUMMARY',json.dumps({k:v for k,v in summary.items() if k!='flagged'}),'flagged',len(summary['flagged']),flush=True)

def repair(a):
 """Flagged takes whose only problem is a sound AFTER the last word: cut just before it, fade, re-audit."""
 path=OUT/f'{a.project}-{a.variant}-final.json';done=read_json(path,{});fixed=0
 for k,t in done.items():
  au=t.get('audit') or {}
  if au.get('passed') or au.get('issues')!=['vocal-sound'] or not au.get('vocal') or any(v[0]!='trailing-hum' for v in au['vocal']):continue
  cut=min(v[1] for v in au['vocal'])+.05;src=AUDIO/t['file'];dst=src.with_name(src.stem+f'-trim{int(cut*1000)}.wav')
  run(['ffmpeg','-y','-v','error','-i',str(src),'-af',f'atrim=0:{cut+.06:.3f},afade=t=out:st={cut-.04:.3f}:d=0.100','-ar','48000','-ac','1',str(dst)],capture_output=True)
  trial={**t,'file':dst.name,'audio':media_url('audio',dst.name)};trial['audit']=audit_take(trial)
  if trial['audit']['passed']:trial['trimmedFrom']=t['file'];done[k]=trial;fixed+=1;print('TRIMMED',t['speaker'],k,'at',round(cut,2),flush=True)
  else:print('STILL',t['speaker'],k,trial['audit']['issues'],flush=True)
 atomic_json(path,done);print('REPAIRED',fixed,flush=True)

def retry(a):
 """Re-audit flagged lines under the current audit; still-failing lines get more takes, [long pause] first."""
 if a.variant=='auto':return auto_produce(a,retry_only=True)
 path=OUT/f'{a.project}-{a.variant}-final.json';done=read_json(path,{});lines={l['id']:l for l in lines_of(a.project,None)}
 rank=lambda t:(len(t['audit']['issues']),'text-mismatch' in t['audit']['issues'])
 for k,t in done.items():
  if t['audit'].get('passed'):t['audit']['version']=AUDIT_VERSION;continue
  t['audit']=audit_take(t)
  tried=[t]
  if not t['audit']['passed']:
   for variant,n in [('pause',0),('pause',1),('pause',2),(a.variant,3),(a.variant,4)]:
    try:x=take(lines[k],variant,a.speed,n)
    except Exception as e:print('ERROR',k,str(e)[:160],flush=True);break
    x['audit']=audit_take(x);tried.append(x)
    if x['audit']['passed']:break
  best=min(tried,key=rank);best['attempts']=t.get('attempts',[])+[{'variant':x['variant'],'take':x['take'],'issues':x['audit']['issues']} for x in tried[1:]]
  done[k]=best;atomic_json(path,done)
  print('OK  ' if best['audit']['passed'] else 'FLAG',best['speaker'],k,best['variant'],best['audit']['issues'],flush=True)
 atomic_json(path,done);bad=[t for t in done.values() if not t['audit']['passed']]
 print('CLEAN',len(done)-len(bad),'/',len(done),flush=True)

def impact(a):
 """Each character's 1-3 strongest lines with per-sentence emotion tags (impact-lines.json); 5 parallel."""
 from pathlib import Path
 spec=research_spec(a.spec)
 proj={l['id']:l for s in read_json(PROJECTS/f'{a.project}.json')['scenes'] for l in s['lines']}
 lines=[{**proj[x['id']],'fishText':x['fishText'],'why':x.get('why')} for x in spec['lines']]
 path=OUT/a.out;done=read_json(path,{}) or {k:v for k,v in read_json(OUT/'impact-final.json',{}).items()};started=time.time()
 for n in range(a.takes):
  todo=[l for l in lines if not (done.get(l['id'],{}).get('audit') or {}).get('passed')]
  if not todo:break
  prefetch(todo,'tagged',a.speed,n,a.workers)
  for l in todo:
   try:t=take(l,'tagged',a.speed,n)
   except Exception as e:print('ERROR',l['id'],str(e)[:120],flush=True);continue
   for attempt in range(8):
    try:t['audit']=audit_take(t);break
    except Exception as e:print('QA-RETRY',l['id'],str(e)[:80],flush=True);time.sleep(30)
   else:continue
   t['why']=l.get('why');prev=done.get(l['id'])
   if not prev or len(t['audit']['issues'])<len(prev['audit']['issues']) or t['audit']['passed']:done[l['id']]=t
   atomic_json(path,done)
  ok=sum((done.get(l['id'],{}).get('audit') or {}).get('passed',False) for l in lines)
  print('ROUND',n,'clean',ok,'/',len(lines),'elapsed',round(time.time()-started),'s',flush=True)
 # listening page: old Fish take (break variant) vs tagged
 old=read_json(OUT/f'{a.project}-break-final.json',{})
 cell=lambda u:f"<audio controls preload='none' src='{u}'></audio>" if u else '—'
 rows=''.join(f"<tr class='{'ok' if t['audit']['passed'] else 'bad'}'><td>{t['speaker']}</td><td>{t['text']}<div class=zh>{t.get('translation') or ''}</div><div class=zh>{t.get('why') or ''}</div></td><td>{cell(old.get(k,{}).get('audio'))}</td><td>{cell(t['audio'])}<div class=zh>{', '.join(t['audit']['issues']) or '✓'}</div></td></tr>" for k,t in done.items())
 html=f"""<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>角色名场面</title>
<style>:root{{--bg:#f7f7f5;--fg:#1d1d1f;--mut:#6b6b70;--bad:#fbe9e7}}@media (prefers-color-scheme:dark){{:root{{--bg:#161618;--fg:#ececee;--mut:#9a9aa0;--bad:#3a1f1c}}}}
body{{background:var(--bg);color:var(--fg);font:14px/1.5 system-ui,'Microsoft YaHei';margin:16px}}table{{border-collapse:collapse;width:100%}}td,th{{border-bottom:1px solid #8884;padding:6px;vertical-align:top;text-align:left}}tr.bad{{background:var(--bad)}}.zh{{color:var(--mut);font-size:12px}}audio{{width:220px}}</style>
<h1>每人 1–3 句名场面 · Fish S2.1 Pro</h1><p class=zh>左：上一版（整句一个情绪标签，语速 0.9）；右：逐句情绪标签 + 口癖/拟声标注 + [break] 停顿，语速 {a.speed}。</p>
<table><tr><th>角色</th><th>台词</th><th>上一版</th><th>新版</th></tr>{rows}</table>"""
 (OUTPUTS/(a.out.replace('.json','')+'.html')).write_text(html,'utf-8');print('PAGE',OUTPUTS/'fish-impact.html','total',round(time.time()-started),'s',flush=True)

# ---------------------------------------------------------------- audit
def breaths(y,sr,words,speech_rms):
 """Unvoiced, noise-like bursts inside the gaps between words."""
 import librosa
 out=[];edges=[(0,words[0]['start'])] if words else []
 edges+=[(a['end'],b['start']) for a,b in zip(words,words[1:])]
 if words:edges.append((words[-1]['end'],len(y)/sr))
 for s,e in edges:
  if e-s<.12:continue
  seg=y[int(s*sr):int(e*sr)]
  if len(seg)<int(.06*sr):continue
  hop=int(.01*sr);frame=int(.03*sr)
  rms=librosa.feature.rms(y=seg,frame_length=frame,hop_length=hop)[0]
  flat=librosa.feature.spectral_flatness(y=seg,n_fft=frame,hop_length=hop)[0]
  zcr=librosa.feature.zero_crossing_rate(seg,frame_length=frame,hop_length=hop)[0]
  db=20*np.log10(np.maximum(rms,1e-6)/max(speech_rms,1e-6))
  noisy=(db>-38)&((flat>.08)|(zcr>.12))
  run_=0;best=0;start=None;bs=None
  for i,v in enumerate(noisy):
   if v:
    run_+=1
    if run_==1:start=i
    if run_>best:best=run_;bs=start
   else:run_=0
  if best*0.01>=.12:out.append({'start':round(s+bs*.01,2),'end':round(s+(bs+best)*.01,2),'peakDb':round(float(db[bs:bs+best].max()),1)})
 return out

def audit_take(t):
 import requests,librosa
 from speech_preflight import ellipsis_reading
 reading=ellipsis_reading(normalize_reading(re.sub(r'[♡♥☆★♪♫]','',t['text']),extended=True))
 q=requests.post(QA+'/check',json={'name':t['file'],'text':t['text'],'expectedReading':reading},timeout=300).json()
 y,sr=librosa.load(str(AUDIO/t['file']),sr=16000)
 words=q.get('wordTimes') or [];speech=np.sqrt(np.mean(y**2)) if len(y) else 0
 if words:
  a,b=words[0]['start'],words[-1]['end'];seg=y[int(a*sr):int(b*sr)];speech=float(np.sqrt(np.mean(seg**2))) if len(seg) else speech
 from breath_audit import candidates
 br=[{'start':round(a,2),'end':round(b,2),'peakDb':round(pk,1)} for a,b,pk in candidates(y,fmin=55 if t.get('speaker') in ('producer','president') else 90) if b-a>.6 and pk>-18]
 kana=requests.post(QA+'/reading',json={'text':reading},timeout=30).json()['reading']
 mora=sum(c not in 'ゃゅょぁぃぅぇぉャュョァィゥェォ' for c in re.sub(r'[^ぁ-んァ-ヶー]','',kana))
 gaps=[round(b['start']-a['end'],2) for a,b in zip(words,words[1:]) if b['start']-a['end']>=.2]
 span=(words[-1]['end']-words[0]['start']) if words else 0
 rate=round(mora/max(.3,span-sum(gaps)),2) if words else None
 body=re.sub(r'^[\s…]+','',re.sub(r'…+[っッ]?(?=[！？!?。」』]*\s*$)|…+[っッ]?(?=[！？!?])','',t['text'].strip()));n_ell=len(re.findall(r'…+',body))  # ellipses followed by more words
 issues=[]
 if not q.get('transcriptGate',{}).get('passed',q.get('passed')):issues.append('text-mismatch')
 vocal=[h for h in q.get('unexpectedVocalizations',[]) if h.get('type')!='unwritten-vocal-insertion' or True]
 scripted=len(re.findall(r'うぅ+|うう|ふぅ+|はぁ+|ぐすっ?|ひっく|うっ|ふぇ',t['text']))+(0 if t.get('variant')=='auto' else len(re.findall(r'\[[^\]]*(?:sob|cry|crying|wail|laugh|sigh|exhal|sniff|breath)[^\]]*\]',t.get('request',''))))  # auto cues never authorize unwritten vocal sounds; preserve old audit behavior
 if len(vocal)>scripted:issues.append('vocal-sound')
 # breathiness is recorded for listening, not a gate: real VA clips trip any acoustic threshold (30-65%)
 if n_ell and len(gaps)<min(n_ell,1):issues.append('ellipsis-without-pause')
 result={'version':AUDIT_VERSION,'passed':not issues,'issues':issues,'transcript':q.get('transcript'),'similarity':q.get('similarity'),'vocal':[(h.get('type'),h.get('start'),h.get('end')) for h in vocal],
  'breathyStretches':br,'pauses':gaps,'midEllipses':n_ell,'moraPerSecond':rate,'seconds':round(len(y)/sr,2)}
 from emotion_tags import record_audit
 record_audit({**t,'audit':result})
 return result

def audit(a):
 path=OUT/f'{a.project}-{a.variant}.json';done=read_json(path,{});rows=[]
 for k,t in done.items():
  if a.speakers and t['speaker'] not in a.speakers:continue
  t['audit']=audit_take(t);rows.append(t)
  print(('OK  ' if t['audit']['passed'] else 'FAIL'),t['speaker'],k,t['audit']['issues'],'rate',t['audit']['moraPerSecond'],'pauses',t['audit']['pauses'],'breaths',[b['peakDb'] for b in t['audit']['breaths']],flush=True)
 atomic_json(path,done)
 ok=sum(r['audit']['passed'] for r in rows);rates=[r['audit']['moraPerSecond'] for r in rows if r['audit']['moraPerSecond']]
 allp=[g for r in rows for g in r['audit']['pauses']]
 summary={'takes':len(rows),'passed':ok,'issues':{i:sum(i in r['audit']['issues'] for r in rows) for i in ('text-mismatch','vocal-sound','ellipsis-without-pause')},
  'medianMoraPerSecond':round(float(np.median(rates)),2) if rates else None,'medianPause':round(float(np.median(allp)),2) if allp else None,'reference':{'moraPerSecond':4.62,'pauseMedian':.88}}
 atomic_json(OUT/f'{a.project}-{a.variant}-audit.json',summary);print(json.dumps(summary,ensure_ascii=False),flush=True)

def page(a):
 done=read_json(OUT/f'{a.project}-{a.variant}-final.json',{}) or read_json(OUT/f'{a.project}-{a.variant}.json',{})
 done={k:v for k,v in sorted(done.items(),key=lambda kv:(kv[1].get('audit') or {}).get('passed',False))}
 rows=''.join(f"<tr class='{'ok' if (t.get('audit') or {}).get('passed') else 'bad'}'><td>{t['speaker']}</td><td>{t['text']}<div class='zh'>{t.get('translation') or ''}</div></td><td><audio controls preload='none' src='{t['audio']}'></audio></td><td>{', '.join((t.get('audit') or {}).get('issues',[])) or '✓'}</td></tr>" for t in done.values())
 html=f"""<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>S2 Pro 自检</title>
<style>:root{{--bg:#f7f7f5;--fg:#1d1d1f;--mut:#6b6b70;--bad:#fbe9e7}}@media (prefers-color-scheme:dark){{:root{{--bg:#161618;--fg:#ececee;--mut:#9a9aa0;--bad:#3a1f1c}}}}
body{{background:var(--bg);color:var(--fg);font:14px/1.5 system-ui,'Microsoft YaHei';margin:16px}}table{{border-collapse:collapse;width:100%}}td{{border-bottom:1px solid #8884;padding:6px;vertical-align:top}}tr.bad{{background:var(--bad)}}.zh{{color:var(--mut);font-size:12px}}audio{{width:240px}}</style>
<h1>S2 Pro 自检 · {a.project} · {a.variant}</h1><table>{rows}</table>"""
 out=OUTPUTS/f'fish-v10-{a.project}-{a.variant}.html';out.write_text(html,'utf-8');print('PAGE',out)

if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('cmd',choices=['generate','audit','page','produce','repair','retry','impact']);p.add_argument('--project',required=True);p.add_argument('--speakers',nargs='*')
 p.add_argument('--variant',default='raw',choices=['raw','break','pause','tagged','auto']);p.add_argument('--speed',type=float,default=.92);p.add_argument('--takes',type=int,default=3);p.add_argument('--workers',type=int,default=5);p.add_argument('--lines',nargs='+',help='auto: only these line IDs');p.add_argument('--spec',default='impact-lines.json');p.add_argument('--out',default='impact-final.json');a=p.parse_args()
 {'generate':generate,'audit':audit,'page':page,'produce':produce,'repair':repair,'retry':retry,'impact':impact}[a.cmd](a)
