"""Chinese caption pages: punctuation and word boundaries, never arbitrary codepoint cuts."""
import re,sys
from core import ROOT,WORK
sys.path.append(str(ROOT/'tools/text-segmentation'))
import jieba
tokenizer=jieba.Tokenizer();tokenizer.cache_file=str(WORK/'jieba-caption.cache')
PROTECTED=['好啦好啦','好了好了','好好好','没关系没关系','不要不要','别走别走','制作人先生','制作人小姐','制作人大人','制作人','プロデューサーさん','P碳','P酱','没关系','怎么回事','为什么','对不起','没事的','大笨蛋','大骗子','事务所','283事务所','生离死别','苦情剧','生离死别苦情剧','引咎辞职','辞职信道具','一声不吭','七零八落','成为第一名','一日独占权','专属制作人契约']
for word in PROTECTED:tokenizer.add_word(word,freq=2000000)
PUNCT='、，,。！？!?；;：:…'
CONNECTORS=('但是','可是','所以','因为','如果','不过','而且','就算','只要','然后','原来','其实','现在','好啦好啦','好了好了')

def clauses(text):
    return [s for s in re.findall(r'[^、，,。！？!?；;：:…]+[、，,。！？!?；;：:…]*|[、，,。！？!?；;：:…]+',text) if s]

def cut_clause(text,limit=17):
    if len(text)<=limit:return [text] if text else []
    result=[]
    while len(text)>limit:
        tokens=list(tokenizer.cut(text,HMM=False));positions=[];at=0
        for token in tokens:
            at+=len(token)
            if 4<=at<=limit and text[at:at+1] not in '，。！？；：、…,.!?;:）”」』':positions.append(at)
        positions=[i for i in positions if not any(m.start()<i<m.end() for word in PROTECTED for m in re.finditer(re.escape(word),text))]
        if not positions:
            # Latin words and established phrases are kept whole whenever they fit.
            positions=[i for i in range(4,limit+1) if not any(a<i<a+len(w) for w in PROTECTED for a in [text.find(w)] if a>=0) and not (text[i-1:i].isascii() and text[i:i+1].isascii() and text[i-1:i].isalnum() and text[i:i+1].isalnum())]
        def score(i):
            cost=(limit-i)*.22+(3 if 0<len(text)-i<4 else 0)
            if text[i-1:i] in '把被的和与让给从':cost+=4
            if text[:i].endswith(('不会','不能','不要','没有','应该','必须','可以','能够','让我','把我','为了','因为','如果','成为','变成','觉得','感到','看着','带着','陪着','所谓','这样的','这种')):cost+=7
            if any(text.startswith(c,i) for c in CONNECTORS):cost-=1.5
            if text[i-1:i] in '，、。！？；：…':cost-=3
            return cost
        cut=min(positions,key=score) if positions else limit
        result.append(text[:cut]);text=text[cut:]
    if text:result.append(text)
    return result

def caption_pages(text,limit=17):
    pages=[];pending=''
    for clause in clauses(text):
        parts=cut_clause(clause,limit)
        for part in parts:
            if pending and len(pending+part)>limit:pages.append(pending);pending=''
            pending+=part
            if pending and pending[-1] in '。！？!?；;':pages.append(pending);pending=''
    if pending:pages.append(pending)
    return pages
