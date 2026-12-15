"""Local fallback for unavailable model alignment: literal spans and semantic anchors."""
import math,re
from pykakasi import kakasi
from bilingual_alignment import mismatch
from semantic_captions import caption_pages

READER=kakasi()
EXTRA=[('プロデューサー',r'制作人|P碳|P酱'),('涙',r'眼泪|泪|哭'),('約束',r'约定|说好|答应'),('どこにも行かない',r'哪儿.*不去|不会离开|不走'),('そば',r'身边|旁边'),('手紙',r'信'),('怖',r'害怕|可怕|怕'),('一人',r'一个人'),('本当',r'真的|真.*吗'),('ごめん',r'对不起|抱歉'),('今日',r'今天')]

def pairs_for(line,pages=None):
 ja,zh=line['text'],line['translation'];pages=pages or caption_pages(zh)
 if ''.join(pages)!=zh or any(not 1<=len(x)<=17 for x in pages):raise ValueError('Edited caption pages changed source or exceeded 17 characters: '+line['id'])
 if len(pages)==1:return [{'ja':ja,'zh':zh}]
 # Morphological token ends are caption timing anchors, not TTS split points.
 positions=[0];cursor=0
 for token in READER.convert(ja):cursor+=len(token['orig']);positions.append(cursor)
 if cursor!=len(ja):positions=[0]+[m.end() for m in re.finditer(r'.+?(?:[、，,。！？!?…]+|$)',ja,re.S)]
 positions=sorted(set(positions+[len(ja)]));ratio=(len(ja)+1)/(len(zh)+1);n=len(pages);dp={(0,0):(0,None)}
 for i,page in enumerate(pages):
  for j,a in enumerate(positions):
   if (i,j) not in dp:continue
   for k in range(j+1,len(positions)):
    if len(positions)-1-k<n-i-1:continue
    b=positions[k];piece=ja[a:b];cost=abs(math.log(((len(piece)+2)/(len(page)+2))/ratio))*.7+mismatch(piece,page)
    cost+=sum(.7 for jp,cn in EXTRA if bool(re.search(jp,piece))!=bool(re.search(cn,page)))
    if i<n-1 and re.search('[、，,。！？!?…]$',piece):cost-=.35
    total=dp[i,j][0]+cost
    if (i+1,k) not in dp or total<dp[i+1,k][0]:dp[i+1,k]=(total,(i,j))
 at=(n,len(positions)-1)
 if at not in dp:raise ValueError('Insufficient literal Japanese token boundaries: '+line['id'])
 result=[]
 while at!=(0,0):
  prev=dp[at][1];i,j=prev;result.append({'ja':ja[positions[j]:positions[at[1]]],'zh':pages[i]});at=prev
 return list(reversed(result))
