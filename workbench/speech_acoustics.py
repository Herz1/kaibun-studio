"""Shared energy intervals for voice measurement and speech QA."""
import numpy as np


def acoustic_intervals(samples,sr=16000):
 window=400;hop=160
 if len(samples)<window:return [],None
 frames=np.lib.stride_tricks.sliding_window_view(samples,window)[::hop];rms=np.sqrt(np.mean(frames*frames,axis=1));threshold=max(.0008,float(np.percentile(rms,95))*.035)
 mask=rms>threshold;active=[];start=None
 for i,value in enumerate(mask):
  if value and start is None:start=i
  if start is not None and (not value or i==len(mask)-1):
   end=i if not value else i+1
   if (end-start)*hop/sr>=.04:active.append([start*hop/sr,min(len(samples)/sr,((end-1)*hop+window)/sr)])
   start=None
 merged=[]
 for a,b in active:
  if merged and a-merged[-1][1]<.13:merged[-1][1]=b
  else:merged.append([a,b])
 return [{'start':round(a,3),'end':round(b,3)} for a,b in merged],threshold
