"""Audible breaths / gasps / sighs / hums inside a voice take — the sounds between words.

Candidates: every stretch without pitch (pyin unvoiced) that is >= 0.18 s and audible
(> -40 dB of the speech level). Each candidate (padded to 0.6 s) is classified zero-shot
with CLAP (laion/clap-htsat-unfused, local cache) against breath / gasp / sigh / hum /
silence / speech prompts. A candidate is a breath when a breath-like prompt wins.

  python -B breath_audit.py <wav> ...
"""
import os,sys,json
from pathlib import Path
import numpy as np

HOP=160
LABELS=['a woman gasping for breath','a woman inhaling sharply before speaking','a woman sighing','a woman humming with her mouth closed','a woman sobbing',
        'quiet silence','a woman speaking japanese','soft room noise']
BREATHY={0,1,2,3,4}
_model=None

def model():
 global _model
 if _model is None:
  snapshots=Path(__file__).resolve().parent/'work/huggingface/hub/models--laion--clap-htsat-unfused/snapshots'
  snap=next((d for d in snapshots.glob('*') if (d/'config.json').is_file()),None)
  if snap is None:
   raise ValueError('本机缺少 CLAP 音频分析模型缓存')
  from transformers import ClapModel,ClapProcessor
  m=ClapModel.from_pretrained(snap,local_files_only=True).eval();p=ClapProcessor.from_pretrained(snap,local_files_only=True)
  import torch
  with torch.no_grad():t=m.get_text_features(**p(text=LABELS,return_tensors='pt',padding=True))
  t=getattr(t,'pooler_output',t);_model=(m,p,t/t.norm(dim=-1,keepdim=True))
 return _model

def classify(chunks):
 import torch,librosa
 m,p,t=model()
 audio=[librosa.resample(c,orig_sr=16000,target_sr=48000) for c in chunks]
 with torch.no_grad():
  a=m.get_audio_features(**p(audio=audio,sampling_rate=48000,return_tensors='pt'))
 a=getattr(a,'pooler_output',a);a=a/a.norm(dim=-1,keepdim=True);return (100*a@t.T).softmax(-1).numpy()

def candidates(y,sr=16000,min_seconds=.18,floor_db=-40,fmin=90):
 import librosa
 f0,voiced,_=librosa.pyin(y,fmin=fmin,fmax=900,sr=sr,frame_length=2048 if fmin<80 else 1024,hop_length=HOP)
 rms=librosa.feature.rms(y=y,frame_length=400,hop_length=HOP)[0][:len(voiced)];voiced=voiced[:len(rms)]
 ref=np.median(rms[voiced]) if voiced.any() else max(rms.max(),1e-6)
 db=20*np.log10(np.maximum(rms,1e-7)/ref)
 out=[];i=0
 while i<len(voiced):
  if voiced[i]:i+=1;continue
  j=i
  while j<len(voiced) and not voiced[j]:j+=1
  loud=db[i:j]>floor_db
  if (j-i)*HOP/sr>=min_seconds and loud.sum()*HOP/sr>=.12:
   k=np.where(loud)[0];s,e=(i+k[0])*HOP/sr,(i+k[-1]+1)*HOP/sr
   out.append((s,e,float(db[i:j].max())))
  i=j
 return out

def breaths(path,min_prob=.5):
 import librosa
 y,sr=librosa.load(str(path),sr=16000)
 cands=candidates(y)
 if not cands:return {'seconds':round(len(y)/sr,2),'events':[]}
 chunks=[]
 for s,e,_ in cands:
  c=(s+e)/2;a=max(0,c-.3) if e-s<.6 else s;b=a+max(.6,e-s);chunks.append(y[int(a*sr):int(b*sr)])
 probs=classify(chunks);events=[]
 for (s,e,peak),pr in zip(cands,probs):
  breathy=float(pr[list(BREATHY)].sum());top=LABELS[int(pr.argmax())]
  if breathy>=min_prob and int(pr.argmax()) in BREATHY:events.append({'start':round(s,2),'end':round(e,2),'peakDb':round(peak,1),'label':top,'p':round(breathy,2)})
 return {'seconds':round(len(y)/sr,2),'candidates':len(cands),'events':events}

if __name__=='__main__':
 for p in sys.argv[1:]:print(p,json.dumps(breaths(p),ensure_ascii=False))
