"""OpenTracks (formerly DOVA-SYNDROME) free BGM: mood-tagged candidate index + official download.

License (opentracks.com/help/articles/license/, read 2026-11-16): free for background use in videos incl.
commercial; credit not required; no redistribution of the files, no AI training, no Content-ID registration,
not as the main content (music-only videos). Per-track creator terms can add conditions -> check the page.

  python -B opentracks.py index [--pages 6]     # list pages by download count per mood category -> candidates
  python -B opentracks.py pick --mood comic --n 5 [--exclude id ...]
Downloads go through sound_cache.ensure(<id>) (one official form post per track, only when a track is used).
"""
import argparse,json,re,sys,time
import requests
from core import LIBRARY,read_json,atomic_json

BASE='https://opentracks.com'
UA={'User-Agent':'Mozilla/5.0 (sc-gws studio; personal fan video BGM selection)'}
CANDIDATES=LIBRARY/'sound_candidates.json'
# our mood vocabulary -> OpenTracks category slugs to list
CATEGORIES={'comic':['comedy'],'daily':['daily-life'],'cute':['lovely'],'sad':['melancholy'],'warm':['healing'],'piano':['piano'],'pop':['pop'],'tense':['tense']}
# OpenTracks keyword (from track JSON-LD) -> Chinese mood labels used in sounds.json / director sheets
KEYWORDS={'ｺﾒﾃﾞｨｰ':'轻快搞笑','楽しい':'轻快','明るい':'明亮','日常':'日常轻松','穏やか':'安静','優しい':'温柔','温かい':'温馨',
 '可愛い':'可爱','切ない':'悲伤抒情','悲しい':'悲伤','寂しい':'寂寞','希望':'温柔释然','感動':'感动','爽やか':'明亮','ﾋｰﾘﾝｸﾞ':'治愈',
 '緊張感':'紧张','不穏':'不安','ｼﾘｱｽ':'严肃','ﾋﾟｱﾉ':'钢琴','お洒落':'时髦','ﾎﾟｯﾌﾟ':'流行','慌ただしい':'慌张','ﾏﾇｹ':'滑稽','怪しい':'可疑',
 'ﾛﾏﾝﾁｯｸ':'温馨浪漫','ﾉｽﾀﾙｼﾞｯｸ':'怀旧','幻想的':'梦幻','落ち着いた':'安静'}
MOODS={'comic':['轻快搞笑','滑稽','慌张'],'daily':['日常轻松','明亮','轻快'],'cute':['可爱'],'sad':['悲伤抒情','悲伤','寂寞'],
 'relief':['温柔释然','温馨','感动','治愈'],'warm':['温馨','温柔','治愈'],'tense':['紧张','不安','可疑'],'romantic':['温馨浪漫','梦幻']}


def get(url,**kw):
 for i in range(4):
  try:
   r=requests.get(url,headers=UA,timeout=30,**kw)
   if r.status_code==200:return r
  except requests.RequestException:pass
  time.sleep(3+i*3)
 raise RuntimeError('fetch failed '+url)


def detail(track_id):
 html=get(f'{BASE}/bgm/detail/{track_id}').text
 data={}
 for block in re.findall(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>',html,re.S):
  try:x=json.loads(block)
  except ValueError:continue
  if isinstance(x,dict) and x.get('@type')=='MusicRecording':data=x;break
 d=re.match(r'PT(?:(\d+)M)?(?:(\d+)S)?',data.get('duration') or '')
 sec=(int(d.group(1) or 0)*60+int(d.group(2) or 0)) if d else None
 kws=data.get('keywords') or []
 return {'title':data.get('name'),'artist':(data.get('byArtist') or {}).get('name'),'seconds':sec,'keywords':kws,
  'vocal':bool(re.search(r'歌もの|ボーカル|vocal',' '.join(kws)+html[:0],re.I)),'loop':'ループ' in html and '○' in html[html.find('ループ'):html.find('ループ')+200]}


def index(a):
 items=read_json(CANDIDATES,[]);have={x['id'] for x in items};added=0
 for mood,slugs in CATEGORIES.items():
  for slug in slugs:
   ids=[]
   for page in range(1,a.pages+1):
    html=get(f'{BASE}/bgm/category/{slug}/',params={'sort':2,'page':page}).text
    ids+= [x for x in dict.fromkeys(re.findall(r'/bgm/detail/(\d+)',html)) if x not in ids];time.sleep(1.0)
   for tid in ids:
    ident=f'ot-{tid}'
    if ident in have:continue
    try:info=detail(tid)
    except Exception as e:print('SKIP',tid,e,flush=True);continue
    time.sleep(1.0)
    if info['vocal'] or not info['seconds'] or not 50<=info['seconds']<=420:print('SKIP',tid,info['title'],info['seconds'],flush=True);continue
    tags=list(dict.fromkeys(KEYWORDS[k] for k in info['keywords'] if k in KEYWORDS))
    items.append({'id':ident,'name':f"OpenTracks · {info['title']}",'work':'OpenTracks','artist':info['artist'],'kind':'bgm','category':'opentracks',
     'tags':tags,'keywords':info['keywords'],'listedUnder':slug,'seconds':info['seconds'],'opentracks':{'detail':int(tid)},
     'sourceUrl':f'{BASE}/bgm/detail/{tid}','license':'OpenTracks 音源利用ライセンス（クレジット不要・再配布禁止）','available':False})
    have.add(ident);added+=1;print('ADD',mood,ident,info['title'],info['seconds'],tags,flush=True)
   atomic_json(CANDIDATES,items)
 print('INDEXED',added,'new; total candidates',len(items),flush=True)


def resolve(item):
 """Official download: GET the download page (CSRF cookie) then POST the form -> signed file URL."""
 s=requests.Session();s.headers.update(UA)
 url=f"{BASE}/bgm/detail/{item['opentracks']['detail']}/download"
 html=s.get(url,timeout=30).text
 token=re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"',html).group(1)
 r=s.post(url,data={'csrfmiddlewaretoken':token,'track':'1'},headers={'Referer':url},allow_redirects=False,timeout=30)
 loc=r.headers.get('Location')
 if r.status_code not in (301,302,303) or not loc:raise ValueError('OpenTracks 下载未返回文件地址')
 return loc,{}


def pick(mood,n=5,exclude=(),min_seconds=70):
 """Best candidates (downloaded or not) for a mood: tag overlap first, then listing order (download rank)."""
 want=MOODS[mood];pool=[x for x in read_json(CANDIDATES,[]) if x.get('category')=='opentracks' and x['id'] not in exclude and (x.get('seconds') or 0)>=min_seconds]
 score=lambda x:(-sum((t in x['tags'])*(len(want)-i) for i,t in enumerate(want)),)
 return sorted([x for x in pool if any(t in x['tags'] for t in want)],key=score)[:n]


if __name__=='__main__':
 sys.path.insert(0,'.')
 ap=argparse.ArgumentParser();sp=ap.add_subparsers(dest='cmd',required=True)
 s=sp.add_parser('index');s.add_argument('--pages',type=int,default=6);s.set_defaults(f=index)
 s=sp.add_parser('pick');s.add_argument('--mood',required=True);s.add_argument('--n',type=int,default=5);s.add_argument('--exclude',nargs='*',default=[])
 s.set_defaults(f=lambda a:[print(x['id'],x['name'],x['seconds'],x['tags']) for x in pick(a.mood,a.n,a.exclude)])
 a=ap.parse_args();a.f(a)
