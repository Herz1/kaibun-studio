"""Voiced sound outside words = hum / moan / drawn-out non-word vocalisation.

Whisper drops non-word humming entirely (no token at all), so a transcript-based check cannot see it.
Here: pyin voiced frames, minus the ASR word spans (padded), grouped into runs. A run of voiced frames
>= MIN_RUN seconds that lies inside a word gap is a hum. Used by fish_segments (gate) and as a scan.

  python -B hum_detect.py scan --takes work/fish-v10/final-takes.json [--out work/fish-v10/hum-scan.json]
"""
import argparse,json,sys
import numpy as np

PAD=.06;MIN_RUN=.18;MIN_DB=-34;MIN_GAP=.5   # dB relative to speech RMS; only gaps between words >= MIN_GAP s count


def voiced_runs(y,sr,fmin=70,fmax=800,hop=160):
 import librosa
 f0,vf,_=librosa.pyin(y,fmin=fmin,fmax=fmax,sr=sr,frame_length=1024,hop_length=hop)
 rms=librosa.feature.rms(y=y,frame_length=1024,hop_length=hop)[0][:len(vf)]
 return vf,rms,hop/sr


def hums(y,sr,words,fmin=70,tail_only=False):
 """Return [(start,end,dbRelSpeech,where)] for voiced runs outside word spans.
 where = lead | gap | tail."""
 vf,rms,step=voiced_runs(y,sr,fmin=fmin)
 if not words:return []
 inside=np.zeros(len(vf),bool)
 for w in words:
  a=max(0,int((w['start']-PAD)/step));b=min(len(vf),int((w['end']+PAD)/step)+1);inside[a:b]=True
 # short gaps between words are timing jitter, not silence: treat them as speech too
 for x,z in zip(words,words[1:]):
  if z['start']-x['end']<MIN_GAP:inside[max(0,int(x['end']/step)):min(len(vf),int(z['start']/step)+1)]=True
 sp=rms[inside&vf];ref=float(np.sqrt(np.mean(sp**2))) if len(sp) else float(rms.max()+1e-9)
 out=[];i=0;n=len(vf);first=words[0]['start'];last=words[-1]['end']
 while i<n:
  if vf[i] and not inside[i]:
   j=i
   while j<n and vf[j] and not inside[j]:j+=1
   s,e=i*step,j*step;db=float(20*np.log10(rms[i:j].mean()/max(ref,1e-9)+1e-9))
   where='lead' if e<=first else 'tail' if s>=last else 'gap'
   if e-s>=MIN_RUN and db>=MIN_DB and (not tail_only or where=='tail'):out.append((round(s,2),round(e,2),round(db,1),where))
   i=j
  else:i+=1
 return out


def scan(a):
 import requests,librosa
 from core import read_json,atomic_json,WORK
 takes=read_json(a.takes);res={};bad=0
 for k,t in takes.items():
  q=requests.post('http://127.0.0.1:7864/check',json={'name':t['file'],'text':t['text']},timeout=300).json()
  y,sr=librosa.load(str(WORK/'audio'/t['file']),sr=16000)
  h=hums(y,sr,q.get('wordTimes') or [],fmin=55 if t.get('speaker') in ('producer','president') else 80)
  res[k]={'speaker':t['speaker'],'text':t['text'],'file':t['file'],'hums':h,'total':round(sum(e-s for s,e,_,_ in h),2)}
  if h:bad+=1
  print('HUM ' if h else 'ok  ',t['speaker'],k,res[k]['total'],h[:4],flush=True)
 atomic_json(a.out,res);print('SCANNED',len(res),'with hum',bad,flush=True)


if __name__=='__main__':
 sys.path.insert(0,'.')
 ap=argparse.ArgumentParser();sp=ap.add_subparsers(dest='cmd',required=True)
 s=sp.add_parser('scan');s.add_argument('--takes',required=True);s.add_argument('--out',default='work/fish-v10/hum-scan.json');s.set_defaults(f=scan)
 a=ap.parse_args();a.f(a)
