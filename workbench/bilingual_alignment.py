"""Semantic landmarks for bilingual clause alignment; never synthesize translations."""
import math,re

ANCHORS=[
 ('script',r'台本|小道具',r'台本|剧本|台词稿|道具|戏文',1.7),
 ('joke',r'エイプリルフール|冗談|勘違い|誤解',r'愚人节|玩笑|误会|恶作剧',.8),
 ('joy',r'やった|よかった|良かった',r'太好了|好耶|太好啦|那就好|幸好',1.8),
 ('letter',r'辞表|辞任届|引責辞任|退任届',r'辞职|辞任|辞呈',1.3),
 ('dislike',r'大っ嫌い|大嫌い',r'最讨厌|最恨',1.4),
 ('trash',r'クズ',r'人渣|渣滓',1.8),
 ('deny-cry',r'誰が泣|泣いたですって',r'谁哭|谁说.*哭',1.2),
 ('release-hand',r'手を離すな',r'手别松开|别松手|别放手',2.2),
 ('truth-question',r'本当[？?]|本当ですか|ほ、ほんと|ほんとですか',r'真、真|真的吗|真[的是]*吗',.8),
 ('written-report',r'始末書',r'检讨',2.0),
 ('pinky',r'指切り|げんまん',r'拉[钩勾]',2.4),
 ('needles',r'針千本|ハリセンボン',r'千根针|千针',2.4),
 ('amusement',r'遊園地',r'游乐园',2.4),
 ('makeup',r'メイク|化粧',r'妆',2.1),
 ('eyelash',r'つけまつげ|まつげ',r'假睫毛|睫毛',2.2),
 ('cafe',r'カフェ|コーヒー',r'咖啡|下午茶',2.1),
 ('pudding',r'プリン',r'布丁',2.4),
 ('tissue',r'ティッシュ',r'纸巾',2.2),
 ('ice',r'氷',r'冰',2.0),
 ('chocolate',r'チョコ',r'巧克力',1.9),
 ('sleeve',r'袖',r'袖',2.0),
 ('hand',r'手をつな|手を繋|手のひら|手に触',r'牵.*手|手掌|触碰.*手',1.2),
 ('promise',r'約束',r'约定|说好了|答应',.7),
 ('heartbreak',r'心が壊れ|心.*壊れ',r'心.*碎',2.0),
 ('ordinary',r'普通すぎ|普通.*から',r'太普通|过于普通',1.5),
 ('painting',r'絵の具|パレット|キャンバス',r'颜料|调色盘|画布',1.8),
 ('compensation',r'お詫び|償いとして|償って',r'补偿|赔偿|赔罪|赔礼',1.5),
 ('mom',r'なーちゃん|甜花',r'奈.*姐姐|甜花',.8),
]

def mismatch(ja,zh):
 return sum(weight for _,a,b,weight in ANCHORS if bool(re.search(a,ja))!=bool(re.search(b,zh)))

def align_fixed(japanese_lines,chinese_text):
 """Keep existing JP/voice IDs fixed; move only existing whole Chinese clauses."""
 raw=[x for x in re.findall(r'[^，,。！？!?；;…]+[，,。！？!?；;…]*|[，,。！？!?；;…]+',chinese_text) if x]
 clauses=[];prefix=''
 for atom in raw:
  if not re.search(r'[\w一-龯]',atom):prefix+=atom;continue
  clauses.append(prefix+atom);prefix=''
 if prefix and clauses:clauses[-1]+=prefix
 n,m=len(japanese_lines),len(clauses)
 if not n or m<n:return None
 ratio=(sum(map(len,japanese_lines))+1)/(len(chinese_text)+1);dp={(0,0):(0,None)}
 for i in range(n):
  for j in range(m+1):
   if (i,j) not in dp:continue
   for end in range(j+1,m-(n-i-1)+1):
    zh=''.join(clauses[j:end]);ja=japanese_lines[i]
    size=abs(math.log(((len(ja)+4)/(len(zh)+4))/ratio))
    punctuation=.22 if zh.endswith(('，',',')) and re.search(r'[。！？!?][」』]*$',ja) else 0
    cost=dp[i,j][0]+size+mismatch(ja,zh)+punctuation
    if (i+1,end) not in dp or cost<dp[i+1,end][0]:dp[i+1,end]=(cost,(i,j))
 if (n,m) not in dp:return None
 result=[];at=(n,m)
 while at!=(0,0):
  previous=dp[at][1];i,j=previous;result.append(''.join(clauses[j:at[1]]));at=previous
 return list(reversed(result))
