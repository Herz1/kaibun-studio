"""Segmented Fish S2.1 Pro voice: no ellipsis, dash or emotion-tag switch is ever sent inside one request.

Why: Fish turns 「……」 / [break] / a mid-request tag switch into a hum or moan, and Whisper drops non-word
hums from its transcript, so the per-line audit cannot see them (user marks 2026-11-16: 105364ae6b,
411d4f567c, 138c1dd6da, a7bced1ff0).

How:
  1. plan(line)  : the tagged request (fishText) + script text -> segments
                   [{text, tags, gapAfter, why}]. Cuts at [break] / [long pause] (written 「……」),
                   at mid-line 「——」, and wherever a new emotion tag starts. Gaps follow what the symbol
                   means (stammer, trailing clause, sentence end, emotion change, interruption).
  2. each segment is its own request ("[tags] text"), 5 in parallel, cached by text/voice/speed/take.
  3. per-segment audit: ASR match on that piece, duration vs mora (a hum makes a piece far too long),
     voiced sound after the last word is trimmed, voiced sound in a long internal gap = retake.
  4. pieces are loudness-matched, trimmed, faded and joined with the planned silences -> one wav per line,
     then the whole line is re-checked by ASR.

  python -B fish_segments.py plan    --project <id> [--lines id ...]            # show segmentation only
  python -B fish_segments.py produce --project <id> --spec full-lines.json [--lines id ...] [--all]
         [--speed 0.8] [--takes 4] --out <project>-seg-final.json
Default selection = lines whose request contains [break]/[long pause]/——/a tag switch (--all for every line).
"""
import argparse,hashlib,json,math,re,sys,time
from pathlib import Path
import numpy as np
from core import research_spec, PROJECTS,WORK,read_json,atomic_json,media_url,run
from speech_readings import normalize_reading
import fish_audio

RULES='seg-rules-2';OUT=WORK/'fish-v10';AUDIO=WORK/'audio';SEG=AUDIO/'seg';QA='http://127.0.0.1:7864'
TAG=re.compile(r'\[[^\]]*\]')
PAUSE={'break','long pause','pause','short pause'}
INTERJ=re.compile(r'^[うぅあぁえぇおぉわはぁふぅひっくぐすんーっ、。！？!?\s]+$')
SMALL='ゃゅょぁぃぅぇぉャュョァィゥェォ'
CLAUSE=re.compile(r'(のに|けど|けれど|から|ので|って|て|で|が|し|たら|ば|のは|には|とは|ても|でも|ながら)$')
FINAL=re.compile(r'(です|ます|ました|でした|だ|よ|ね|な|わ|の|か|さん|くん|ちゃん|[。！？!?])$')


def kana_mora(text):
 import pykakasi
 k=''.join(x['hira'] for x in pykakasi.kakasi().convert(text))
 return sum(1 for c in re.sub(r'[^ぁ-んァ-ヶー]','',k) if c not in SMALL)


def _clean(text):
 """Symbols the model must never see. Returns (spoken text, extra tags implied by the symbols)."""
 extra=[]
 t=text.strip()
 if re.search(r'[—―]{1,2}\s*[！!]',t) or re.search(r'[—―]{2}$',t):extra.append('drawn out')
 t=re.sub(r'[—―]+','',t)
 t=re.sub(r'(?<=[ぁ-んァ-ヶ])[〜～]','ー',t);t=re.sub(r'[〜～]','',t)
 t=re.sub(r'…+[っッ]?','',t)
 t=re.sub(r'[『』「」【】（）()♡♥☆★♪♫]','',t)
 t=re.sub(r'^[、。\s]+','',t);t=re.sub(r'\s+',' ',t).strip()
 return t,extra


def _gap(prev_text,next_text,marker,tags_changed):
 """Silence after a piece, from what the cut means. Reference: breath gaps median 0.88 s, p90 2.2 s."""
 p=prev_text.rstrip('、 ')
 if marker=='long pause':g,why=1.0,'长停（原文「……」+空格/换段）'
 elif marker=='dash':g,why=.18,'破折号：被打断/抢话，短切'
 elif marker=='interj':g,why=.15,'哭喊/叹词紧接'
 elif marker=='tag':
  g,why=(.42,'句末换情绪') if re.search(r'[。！？!?]$',p) else (.22,'句中换情绪（逗号处）')
 else:  # written 「……」
  core=re.sub(r'[、。！？!?\s]','',p)
  if len(core)<=3:g,why=.32,'口吃/犹豫（短语后的……）'
  elif CLAUSE.search(core):g,why=.62,'话说一半（从句后的……）'
  elif FINAL.search(core):g,why=.78,'说完后沉默（句末……）'
  else:g,why=.55,'句中停顿（……）'
 if tags_changed and marker!='tag':g+=.15;why+='＋情绪转换'
 return round(min(g,1.2),2),why


def plan(fish_text, *, count_mora=kana_mora):
 """fishText ([tags] text [break] ... ) -> segments. Tags carry over to following pieces until replaced."""
 tokens=[t for t in re.split(r'(\[[^\]]*\]|[—―]{2}(?=\s*[^\s！!？?。]))',fish_text) if t and t.strip()]
 pieces=[];active=[];buf='';collecting=False
 def flush(marker):
  nonlocal buf
  text,extra=_clean(buf)
  if re.sub(r'[！？!?、。\s]','',text):pieces.append({'text':text,'tags':list(dict.fromkeys(active+extra)),'marker':marker})
  buf=''
 for tok in tokens:
  if TAG.fullmatch(tok):
   name=tok[1:-1].strip()
   if name.lower() in PAUSE:flush('long pause' if name.lower()=='long pause' else 'break');collecting=False;continue
   if _clean(buf)[0]:flush('tag')
   active=(active+[name]) if collecting else [name];collecting=True   # adjacent tags form one group
  elif re.fullmatch(r'[—―]{2}',tok):buf+=tok;flush('dash');collecting=False
  else:buf+=tok;collecting=False if _clean(tok)[0] else collecting
 flush(None)
 # a wordless wail/sob after a sentence (「うわあああん！！」) becomes its own piece: ASR cannot transcribe it
 split=[]
 for p in pieces:
  parts=[x for x in re.split(r'(?<=[！？!?])(?![！？!?])',p['text']) if re.sub(r'[！？!?、。\s]','',x)]
  if len(parts)>1 and any(INTERJ.match(x) and count_mora(x)>=4 for x in parts):
   for i,x in enumerate(parts):split.append({**p,'text':x.strip(),'marker':'interj' if i<len(parts)-1 else p['marker']})
  else:split.append(p)
 pieces=split
 # gaps
 for i,s in enumerate(pieces):
  if i==len(pieces)-1:s['gapAfter']=0;s['why']='句末';continue
  nxt=pieces[i+1];changed=s['tags']!=nxt['tags']
  s['gapAfter'],s['why']=_gap(s['text'],nxt['text'],s['marker'] or 'tag',changed)
 # a run of tiny pieces (e.g. 「わ、」) is too short to generate alone: merge into the next with a comma
 merged=[]
 for s in pieces:
  short=merged and (count_mora(merged[-1]['text'])<2 and not INTERJ.match(merged[-1]['text']) or INTERJ.match(merged[-1]['text']) and count_mora(merged[-1]['text'])<4)
  if short:
   m=merged.pop();head=m['text'].rstrip('、');s={**s,'text':head+('' if re.search(r'[！？!?。]$',head) else '、')+s['text'],'tags':m['tags'] or s['tags']}
  merged.append(s)
 for s in merged:s.pop('raw',None);s.pop('marker',None)
 return merged


def needs_segments(fish_text):
 tags=[t for t in TAG.findall(fish_text) if t[1:-1].strip().lower() not in PAUSE]
 body=TAG.sub('',fish_text)
 lead=re.match(r'^\s*(\[[^\]]*\]\s*)+',fish_text)
 later_tags=len(tags)-(len(TAG.findall(lead.group(0))) if lead else 0)
 return bool(re.search(r'\[(break|long pause)\]',fish_text) or re.search(r'[—―]{2}\s*[^\s！!？?。]',body) or later_tags>0 or '…' in body)


# ---------------------------------------------------------------- generation
ACTION=re.compile(r'running|breath|pant|sob|wail|sniff|shak|trembl|starting to|almost|gasp|whisper|turning|exhal|sigh|cough|laugh|drawn',re.I)

def degrade(tags):
 """Retry tags: keep the emotion words, drop action / breath / vocal-noise cues that make Fish pant or hum."""
 out=[]
 for t in tags:
  parts=[p.strip() for p in t.split(',') if p.strip() and not ACTION.search(p)]
  if parts:out.append(', '.join(parts[:2]))
 return out


def seg_take(seg,who,speed,n,temperature=None,top_p=None,use_zero_shot=False):
 SEG.mkdir(parents=True,exist_ok=True)
 tags=seg['tags'] if n<2 else degrade(seg['tags'])
 import fish_pronunciation
 prof=fish_pronunciation.character_tts_profile(who)
 eff_temp=prof['temperature'] if temperature is None else temperature
 eff_top_p=prof['top_p'] if top_p is None else top_p
 eff_norm=prof['normalize']
 cleaned=fish_pronunciation.prepare_fish_text(seg['text'],who)
 req=(' '.join(f'[{t}]' for t in tags)+' '+normalize_reading(cleaned,extended=True)).strip()
 refs=fish_pronunciation.resolve_zero_shot_references(who) if use_zero_shot else None
 cache_key=['seg',req,fish_audio.voice_cache_id(who),fish_audio.FISH_MODEL,speed,n]
 if temperature is not None or top_p is not None or use_zero_shot or not eff_norm:
  cache_key.append({'temperature':eff_temp,'top_p':eff_top_p,'normalize':eff_norm,'zs':bool(refs)})
 key=hashlib.sha256(json.dumps(cache_key,ensure_ascii=False).encode()).hexdigest()[:24]
 wav=SEG/f'seg-{key}.wav'
 if not wav.exists():
  raw=fish_audio.request_audio(req,who,{'speed':speed,'volume':0},temperature=eff_temp,top_p=eff_top_p,references=refs,normalize=eff_norm)
  tmp=wav.with_suffix('.src.wav');tmp.write_bytes(raw)
  run(['ffmpeg','-y','-v','error','-i',str(tmp),'-ar','48000','-ac','1',str(wav)],capture_output=True);tmp.unlink()
 return {'request':req,'file':wav.name,'take':n}


def qa(path,text,reading=None):
 import requests
 for attempt in range(8):
  try:
   r=requests.post(QA+'/check',json={'name':str(path),'text':text,**({'expectedReading':reading} if reading else {})},timeout=300)
   if r.status_code==200:return r.json()
  except Exception as e:print('QA-RETRY',str(e)[:80],flush=True)
  time.sleep(20)
 raise RuntimeError('QA server unavailable')


def sound_bounds(y,sr,words,text):
 """Cut points that follow the real sound, not Whisper's word times (Whisper ends the last word early:
 2026-11-16 build cut 170/368 pieces >0.15 s before their sound ended -> user heard sentences cut off).
 End = where energy falls below -30 dB of the piece's speech level, +0.12 s; capped after the last word
 (0.5 s, 1.0 s for written long vowels) so a trailing hum is still removed."""
 hop=int(.01*sr);n=max(1,(len(y)-2*hop)//hop)
 rms=np.array([np.sqrt(np.mean(y[i*hop:i*hop+2*hop]**2)) for i in range(n)])
 act=np.where(rms>np.percentile(rms,95)*10**(-30/20))[0]
 if not len(act):return 0.0,len(y)/sr
 e_start,e_end=act[0]*.01,(act[-1]+2)*.01
 if not words:return max(0,e_start-.03),min(len(y)/sr,e_end+.12)
 w_start=words[0]['start'];last=words[-1]
 w_end=max(last['end'],last['start']+.085*max(1,len(last.get('text') or 'あ')))
 long_vowel=bool(re.search(r'[ーぁぃぅぇぉ〜～っ][。！？!?、]*$',text))
 end=min(e_end+.12,w_end+(1.0 if long_vowel else .5))
 end=max(end,w_end+.12)
 start=max(0,min(w_start-.06,e_start-.03))
 return round(start,3),round(min(end,len(y)/sr),3)


def audit_segment(seg,t,who,*,retained_edges=False):
 """Return audit dict with trim points. Checks: text, too-long (hum), voiced tail / internal-gap voice."""
 import librosa
 from hum_detect import hums
 path=SEG/t['file'];y,sr=librosa.load(str(path),sr=16000)
 q=qa(path.relative_to(AUDIO).as_posix(),seg['text'])
 words=q.get('wordTimes') or [];mora=max(1,kana_mora(seg['text']));issues=[]
 interj=bool(INTERJ.match(seg['text']))
 if not words:
  issues.append('no-words') if not interj else None
 if not interj and not q.get('transcriptGate',{}).get('passed',q.get('passed')):
  if (q.get('similarity') or 0)<.92:issues.append('text-mismatch')
 h=hums(y,sr,words,fmin=55 if who in ('producer','producer_v1','president') else 80) if words else []
 tail=[x for x in h if x[3]=='tail'];inner=[x for x in h if x[3]=='gap']
 start,end=sound_bounds(y,sr,words,seg['text'])
 vocal=q.get('unexpectedVocalizations') or []
 # Production callers can check edge detections against the actual retained interval.
 vocal=[v for v in vocal if v.get('type') not in ('trailing-hum','leading-hum') or
        retained_edges and min(end,v['end'])-max(start,v['start'])>=.12]
 speech=end-start;limit=mora/2.6+.9+(.5 if interj else 0)
 if speech>limit:issues.append('too-long')
 crying=any(re.search(r'cry|sob|wail|tear',t,re.I) for t in seg['tags'])
 if inner and not (crying and sum(e-s for s,e,_,_ in inner)<1.0):issues.append('voice-in-gap')
 if vocal and not interj:issues.append('vocal-sound')
 return {'passed':not issues,'issues':issues,'start':round(start,3),'end':round(end,3),'mora':mora,'speech':round(speech,2),'limit':round(limit,2),
  'transcript':q.get('transcript'),'similarity':q.get('similarity'),'hums':h,
  **({'vocalizations':vocal,'transcriptGate':q.get('transcriptGate',{}),'wordTimes':words} if retained_edges else {})}


def join(line_id,parts,speed,preserve_dynamics=False,*,output_dir=None):
 """Trim, loudness-match, fade and concatenate pieces with planned silences -> work/audio/fishseg-*.wav."""
 import soundfile as sf
 sr=48000;chunks=[];levels=[]
 for p in parts:
  y,_=sf.read(str(SEG/p['file']),dtype='float32')
  a,b=int(p['audit']['start']*sr),int(p['audit']['end']*sr);y=y[a:b].copy()
  f=int(.012*sr);fo=int(.06*sr)
  if len(y)>f+fo:y[:f]*=np.linspace(0,1,f);y[-fo:]*=np.linspace(1,0,fo)
  chunks.append(y);levels.append(float(np.sqrt(np.mean(y**2))+1e-9))
 ref=float(np.median(levels));out=[np.zeros(int(.05*sr),np.float32)]
 for y,lv,p in zip(chunks,levels,parts):
  g=min(1.22,max(.82,ref/lv)) if preserve_dynamics else min(1.6,max(.6,ref/lv));out.append(y*g)
  if p['gapAfter']:out.append(np.zeros(int(p['gapAfter']*sr),np.float32))
 out.append(np.zeros(int(.08*sr),np.float32));y=np.concatenate(out);pk=float(np.abs(y).max())
 if pk>.97:y*=.97/pk
 cache_key=[line_id]+[(p['file'],p['audit']['start'],p['audit']['end'],p['gapAfter']) for p in parts]
 if preserve_dynamics:cache_key.append('dyn')
 key=hashlib.sha256(json.dumps(cache_key).encode()).hexdigest()[:20]
 dst=(AUDIO if output_dir is None else Path(output_dir))/f'fishseg-{key}.wav';sf.write(str(dst),y,sr);return dst


def segment_expressive_score(seg,take,who):
 """仅评价干净候选的表现力；声学分析失败时保留稳定基础分。"""
 from emotion_tags import acoustic_features,family_of
 base=.5+(.15 if take.get('take',0)<2 else 0)
 tags=seg.get('tags') or [];families={family_of(tag) for tag in tags};intent=' '.join(tags).lower()
 tension=bool(families & {'angry','crying','pleading','surprised','worried'} or re.search(r'shout|furious|angry|desperate|sobbing|cry|breaking|tsundere|flustered|pained|gasp',intent))
 tender=bool(families & {'whisper','sad','relieved'} or re.search(r'whisper|gentle|vulnerable|soft|calm|sad',intent))
 if not tension and not tender:return base
 try:
  features=acoustic_features({**take,'path':str(SEG/take['file'])})
  energy=float(features['energy']);pitch=float(features['pitchMean']);span=float(features['pitchRange'])
  if not all(math.isfinite(v) for v in (energy,pitch,span)) or pitch<=0 or span<0:return base
 except Exception:
  return base
 # 相对音域适应男女声的基频差异；能量奖励有上界，避免把嘶吼当作无限加分项。
 ratio=span/max(80 if who in ('producer','producer_v1','president') else 120,pitch)
 if tension:return base+.4*min(1,ratio/.9)+.3*min(1,max(0,(energy+38)/26))
 return base+.35*math.exp(-((energy+28)/12)**2)+.25*math.exp(-((ratio-.35)/.35)**2)


def produce_line(l,fish_text,speed,takes,who,*,temperature=None,top_p=None,preserve_dynamics=False,expressive=False,
                 planned=None,take_offset=None,detailed=False):
 segs=plan(fish_text) if planned is None else planned;parts=[]
 for s in segs:
  tried=[];passed_takes=[]
  tags=[tag.strip().lower() for group in s['tags'] for tag in group.split(',') if tag.strip()]
  select_expressive=expressive and bool(tags) and not all(tag in {'neutral','calm','composed','matter of fact'} for tag in tags)
  for n in range(takes):
   index=n if take_offset is None else -take_offset-n if n<2 else take_offset+n
   t=seg_take(s,who,speed,index,temperature=temperature,top_p=top_p)
   t['audit']=audit_segment(s,t,who,retained_edges=True) if detailed else audit_segment(s,t,who)
   tried.append(t)
   if t['audit']['passed']:passed_takes.append(t)
   if not detailed and len(passed_takes)>=(2 if select_expressive else 1):break
  if detailed:
   best=min(tried,key=lambda t:(not t['audit']['passed'],len(t['audit']['issues']),-(t['audit'].get('similarity') or 0)))
  elif select_expressive and passed_takes:
   scored=[(segment_expressive_score(s,t,who),t) for t in passed_takes]
   score,best=max(scored,key=lambda pair:pair[0]);best={**best,'expressiveScore':score}
  else:best=min(passed_takes or tried,key=lambda t:(len(t['audit']['issues']),'text-mismatch' in t['audit']['issues'],t['audit']['speech']))
  parts.append({**s,**best,'attempts':[x['audit']['issues'] for x in tried]})
  if detailed:parts[-1]['attemptDetails']=tried
 wav=join(l['id'],parts,speed,preserve_dynamics=preserve_dynamics)
 full={} if detailed else qa(wav.name,l['text'])
 bad=[p for p in parts if not p['audit']['passed']]
 issues=sorted({i for p in bad for i in p['audit']['issues']})
 if not detailed and (full.get('similarity') or 0)<.8:issues.append('line-text-mismatch')
 return {'id':l['id'],'speaker':l['speaker'],'text':l['text'],'translation':l.get('translation'),'request':' | '.join(p['request'] for p in parts),
  'file':wav.name,'audio':media_url('audio',wav.name),'speed':speed,'variant':'segmented',
  **({'temperature':temperature} if temperature is not None else {}),**({'top_p':top_p} if top_p is not None else {}),
  **({'preserveDynamics':True} if preserve_dynamics else {}),**({'expressive':True} if expressive else {}),
  'segments':[{k:p[k] for k in ('text','tags','gapAfter','why','request','file','take','attempts','expressiveScore','attemptDetails') if k in p}|{'audit':{k:v for k,v in p['audit'].items() if k!='hums'}} for p in parts],
  'audit':{'version':'seg-1','passed':not issues,'issues':issues,'transcript':full.get('transcript'),'similarity':full.get('similarity')}}


def _spec_entries(a):
 spec=research_spec(a.spec)
 entries={x['id']:dict(x) for x in spec['lines']}
 for entry in entries.values():
  if not isinstance(entry.get('preserveDynamics',False),bool):raise ValueError('preserveDynamics 必须为布尔值')
 return entries


def _spec(a):
 return {k:entry['fishText'] for k,entry in _spec_entries(a).items()}


def _plan_key(fish_text,*,speed=.8,temperature=None,top_p=None,preserve_dynamics=False,expressive=False):
 """默认规格逐字保留旧计划键，只有非默认参数才扩展缓存身份。"""
 key=json.dumps([[s['text'],s['tags'],s['gapAfter']] for s in plan(fish_text)],ensure_ascii=False)+RULES
 options={}
 if speed!=.8:options['speed']=speed
 if temperature is not None:options['temperature']=temperature
 if top_p is not None:options['top_p']=top_p
 if preserve_dynamics:options['preserveDynamics']=True
 if expressive:options['expressive']=True
 return key+(json.dumps(options,ensure_ascii=False,sort_keys=True) if options else '')


def cmd_plan(a):
 spec=_spec(a);proj={l['id']:l for s in read_json(PROJECTS/f'{a.project}.json')['scenes'] for l in s['lines']}
 ids=a.lines or [k for k,v in spec.items() if needs_segments(v)]
 for k in ids:
  print(k,proj[k]['speaker'],proj[k]['text']);print('   ',spec[k])
  for s in plan(spec[k]):print('    -',s['tags'],s['text'],'| gap',s['gapAfter'],s['why'])
 print('LINES',len(ids),'of',len(spec))


def cmd_produce(a):
 from concurrent.futures import ThreadPoolExecutor,as_completed
 entries=_spec_entries(a);spec={k:entry['fishText'] for k,entry in entries.items()};proj={l['id']:l for s in read_json(PROJECTS/f'{a.project}.json')['scenes'] for l in s['lines']}
 ids=a.lines or [k for k,v in spec.items() if a.all or needs_segments(v)]
 path=OUT/a.out;done=read_json(path,{})
 def options(k):
  entry=entries[k]
  return {'speed':float(entry.get('speed') or a.speed),'temperature':entry.get('temperature'),'top_p':entry.get('top_p'),
          'preserve_dynamics':bool(entry.get('preserveDynamics',False)),'expressive':bool(getattr(a,'expressive',False))}
 key=lambda k:_plan_key(spec[k],**options(k))
 todo=[k for k in ids if not (done.get(k,{}).get('text')==proj[k]['text'] and done[k].get('planKey')==key(k))]
 # prefetch take 0 of every piece, 5 at a time (free S2.1 Pro concurrency)
 jobs=[(s,fish_audio.line_voice(proj[k]),options(k)) for k in todo for s in plan(spec[k])]
 started=time.time()
 with ThreadPoolExecutor(5) as pool:
  fs=[pool.submit(seg_take,s,w,o['speed'],0,temperature=o['temperature'],top_p=o['top_p']) for s,w,o in jobs]
  for f in as_completed(fs):
   try:f.result()
   except Exception as e:print('ERROR prefetch',str(e)[:160],flush=True)
 print('PREFETCH',len(jobs),'pieces in',round(time.time()-started),'s',flush=True)
 def one(k):
  l=proj[k];o=options(k);return k,produce_line(l,spec[k],o['speed'],a.takes,fish_audio.line_voice(l),**{name:v for name,v in o.items() if name!='speed'})
 with ThreadPoolExecutor(a.workers) as pool:
  for f in as_completed([pool.submit(one,k) for k in todo]):
   try:k,r=f.result()
   except Exception as e:print('ERROR',str(e)[:200],flush=True);continue
   r['fishText']=spec[k];r['planKey']=key(k);done[k]=r;atomic_json(path,done)
   print('OK  ' if r['audit']['passed'] else 'FLAG',r['speaker'],k,len(r['segments']),'pieces',r['audit']['issues'],round(time.time()-started),'s',flush=True)
 bad={k:v['audit']['issues'] for k,v in done.items() if not v['audit']['passed']}
 print('DONE',len(done),'clean',len(done)-len(bad),'flagged',json.dumps(bad,ensure_ascii=False),flush=True)


def cmd_rejoin(a):
 """Re-cut the already chosen pieces with the current sound_bounds and rebuild each line (no new Fish calls)."""
 from concurrent.futures import ThreadPoolExecutor,as_completed
 import librosa
 path=OUT/a.out;done=read_json(path,{});ids=a.lines or list(done)
 def one(k):
  t=done[k];who=t['speaker'];parts=[]
  for s in t['segments']:
   y,sr=librosa.load(str(SEG/s['file']),sr=16000)
   q=qa((SEG/s['file']).relative_to(AUDIO).as_posix(),s['text'])
   st,en=sound_bounds(y,sr,q.get('wordTimes') or [],s['text'])
   parts.append({**s,'audit':{**s['audit'],'start':st,'end':en,'speech':round(en-st,2),'bounds':'sound-v2'}})
  wav=join(k,parts,t['speed'],preserve_dynamics=bool(t.get('preserveDynamics',False)))
  return k,{**t,'segments':parts,'file':wav.name,'audio':media_url('audio',wav.name)}
 with ThreadPoolExecutor(3) as pool:
  for f in as_completed([pool.submit(one,k) for k in ids]):
   k,r=f.result();done[k]=r;atomic_json(path,done);print('REJOINED',r['speaker'],k,r['file'],flush=True)
 print('REJOIN DONE',len(ids),flush=True)


def cmd_apply(a):
 """Register passed segmented takes as review candidates and choose them (snapshot + inbox entry per line)."""
 import review
 done=read_json(OUT/a.out,{});cand_path=review._folder(a.project)/'candidates.json';ok=0
 ids=a.lines or [k for k,v in done.items() if v['audit']['passed']]
 for k in ids:
  t=done[k];cands=read_json(cand_path,{})
  entry={kk:t[kk] for kk in ('file','audio','text','request','speed','variant','segments','audit')}
  # fishText 与工程句子的 fishText 比对（review.choose 据此判断标签是否过期）；tagSource 保留旧字段名兼容
  entry.update(speaker=t['speaker'],translation=t.get('translation'),source='fish_segments',fishText=t.get('fishText'),tagSource=t.get('fishText'),createdAt=time.time())
  entry.update({name:t[name] for name in ('temperature','top_p','preserveDynamics','expressive') if name in t})
  cands[k]=[c for c in cands.get(k,[]) if c['file']!=t['file']]+[entry];atomic_json(cand_path,cands)
  try:review.choose(a.project,k,t['file'],a.by);ok+=1;print('CHOSEN',t['speaker'],k,flush=True)
  except Exception as e:print('FAIL',k,e,flush=True)
 print('APPLIED',ok,'/',len(ids),flush=True)


if __name__=='__main__':
 ap=argparse.ArgumentParser();sp=ap.add_subparsers(dest='cmd',required=True)
 s=sp.add_parser('rejoin');s.add_argument('--project');s.add_argument('--out',default='seg-final.json');s.add_argument('--lines',nargs='*');s.set_defaults(f=cmd_rejoin)
 s=sp.add_parser('apply');s.add_argument('--project',required=True);s.add_argument('--out',default='seg-final.json');s.add_argument('--lines',nargs='*');s.add_argument('--by',default='claude');s.set_defaults(f=cmd_apply)
 for name,f in (('plan',cmd_plan),('produce',cmd_produce)):
  s=sp.add_parser(name);s.add_argument('--project',required=True);s.add_argument('--spec',default='full-lines.json');s.add_argument('--lines',nargs='*')
  s.add_argument('--all',action='store_true');s.add_argument('--speed',type=float,default=.8);s.add_argument('--takes',type=int,default=4)
  s.add_argument('--workers',type=int,default=2);s.add_argument('--out',default='seg-final.json');s.set_defaults(f=f)
  if name=='produce':s.add_argument('--expressive',action='store_true',help='从至少两个通过自检的情绪候选中选择表现力较高者')
 a=ap.parse_args();a.f(a)
