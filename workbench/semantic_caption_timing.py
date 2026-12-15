"""Map literal bilingual semantic phrases to retained Japanese word times.

The Chinese text is never translated, padded, or cut by a duration ratio. A
bounded timing adjustment prevents flashes while preserving order and coverage.
"""
import difflib,re,unicodedata
from functools import lru_cache
from pykakasi import kakasi
from speech_readings import normalize_reading,comparison_numbers
from memory_delivery import READINGS

READER=kakasi();VERSION='semantic-pairs-word-time-v8'
PROTECTED=['制作人先生','制作人大人','好啦好啦','好了好了','P碳','P酱','生离死别','苦情剧','引咎辞职','辞职信道具','一声不吭','七零八落']

def literal(s):return re.sub(r'\s+','',s)

@lru_cache(maxsize=30000)
def reading(s):
 s=unicodedata.normalize('NFKC',comparison_numbers(normalize_reading(s)))
 for a,b in READINGS.items():s=s.replace(a,b)
 s=re.sub(r'\s+','',s)
 return re.sub(r'[^ぁ-ん]','',''.join(x['hira'] for x in READER.convert(s))).replace('っ','')

def word_boundaries(segment):
 expected=reading(segment['text']);words=segment.get('timingWords') or segment.get('quality',{}).get('wordTimes') or [];heard='';times=[]
 duration=segment['end']-segment['start']
 for w in words:
  text=reading(w['text']);n=len(text)
  for i in range(n):times.append((max(0,min(duration,w['start']+(w['end']-w['start'])*i/n)),max(0,min(duration,w['start']+(w['end']-w['start'])*(i+1)/n))))
  heard+=text
 if not expected:return [0]
 if not heard:
  edge=segment.get('sourceSlice',{});a=edge.get('keptLeading',0);b=duration-edge.get('keptTrailing',0)
  return [a+(b-a)*i/len(expected) for i in range(len(expected)+1)]
 output=[None]*(len(expected)+1)
 for tag,a,b,c,d in difflib.SequenceMatcher(None,expected,heard,autojunk=False).get_opcodes():
  if a==b:continue
  start=times[c][0] if c<len(times) else times[-1][1];end=times[d-1][1] if d>c else start
  for j in range(b-a+1):output[a+j]=start+(end-start)*j/(b-a)
 if output[0] is None:output[0]=times[0][0]
 if output[-1] is None:output[-1]=times[-1][1]
 previous=0
 for i,value in enumerate(output):
  value=previous if value is None else max(previous,value);output[i]=max(0,min(duration,value));previous=output[i]
 return output

def validate_pairs(line,pairs):
 problems=[]
 if ''.join(u['ja'] for u in pairs)!=line['text']:problems.append('Japanese source differs')
 if ''.join(u['zh'] for u in pairs)!=line['translation']:problems.append('Chinese source differs')
 if any(not 1<=len(u['zh'])<=17 for u in pairs):problems.append('caption length')
 text=line['translation'];cuts=[];at=0
 for pair in pairs[:-1]:at+=len(pair['zh']);cuts.append(at)
 for word in PROTECTED:
  start=text.find(word)
  while start>=0:
   if any(start<c<start+len(word) for c in cuts):problems.append('protected phrase split: '+word)
   start=text.find(word,start+1)
 return problems

def caption_plan(line,pairs):
 errors=validate_pairs(line,pairs)
 if errors:raise ValueError(line['id']+': '+', '.join(errors))
 segments=line['speechSegments'];source=literal(line['text']);joined=''.join(literal(s['text']) for s in segments)
 # Whitespace is editorial, but all lexical characters must match.
 if source!=joined:raise ValueError('Speech unit literal coverage differs: '+line['id'])
 offsets=[];at=0
 for s in segments:
  n=len(literal(s['text']));offsets.append((at,at+n,s,word_boundaries(s)));at+=n
 def position(index):
  if index<=0:return 0.
  if index>=len(source):return line['audioDuration']
  for a,b,s,times in offsets:
   if a<=index<b:
    k=min(len(times)-1,len(reading(literal(s['text'])[:index-a])))
    return s['start']+times[k]
  return line['audioDuration']
 proposed=[0.];at=0
 for u in pairs[:-1]:at+=len(literal(u['ja']));proposed.append(position(at))
 end=float(line.get('duration',line['audioDuration']))
 minimum=[max(.95,min(2.5,len(re.sub('[，。！？…、,.!?；;：:♡☆]','',u['zh']))/7)) for u in pairs]
 demand=sum(minimum);scaled=demand>end
 if scaled:minimum=[x*end/demand for x in minimum]
 starts=[0.]
 for i,desired in enumerate(proposed[1:],1):
  latest=end-sum(minimum[i:]);earliest=starts[-1]+minimum[i-1]
  starts.append(min(latest,max(earliest,desired)))
 cues=[{'start':round(starts[i],4),'end':round(starts[i+1] if i+1<len(starts) else end,4),'text':u['zh'],'sourceJapanese':u['ja'],'proposedStart':round(proposed[i],4)} for i,u in enumerate(pairs)]
 return cues,{'version':VERSION,'semanticSourceCoverage':True,'minimumDisplaySeconds':round(min(c['end']-c['start'] for c in cues),4),'maxReadingCharactersPerSecond':round(max(len(re.sub('[，。！？…、,.!?；;：:♡☆]','',c['text']))/max(.01,c['end']-c['start']) for c in cues),3),'timingAdjustedPages':sum(abs(c['start']-c['proposedStart'])>.08 for c in cues),'insufficientReadTime':scaled,'method':'literal bilingual phrases → Japanese word boundaries; monotonic minimum display constraints, no voice acceleration'}
