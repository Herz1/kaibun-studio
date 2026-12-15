"""Small, on-demand audio downloads with a hard shared 1.5 GB source/cache cap."""
import hashlib,json,threading,time
from pathlib import Path
from urllib.parse import urlparse
import requests
from core import LIBRARY,WORK,asset_path,read_json,atomic_json,media_url,probe_audio,run

LIMIT=1_500_000_000
LOCK=threading.RLock()
CATALOG=LIBRARY/'sound_candidates.json'

def resolve_public_video(spec):
 headers={'User-Agent':'Mozilla/5.0','Referer':'https://www.bilibili.com/'}
 r=requests.get('https://api.bilibili.com/x/web-interface/view',params={'bvid':spec['bvid']},headers=headers,timeout=20);r.raise_for_status();data=r.json()
 if data.get('code')!=0:raise ValueError('公开音乐分集暂不可读取')
 page=next((x for x in data['data']['pages'] if spec['partContains'].lower() in x['part'].lower()),None)
 if not page:raise ValueError('没有找到已指定的音乐分集')
 r=requests.get('https://api.bilibili.com/x/player/playurl',params={'bvid':spec['bvid'],'cid':page['cid'],'fnval':16,'qn':16,'fourk':0},headers=headers,timeout=20);r.raise_for_status();data=r.json()
 audio=data.get('data',{}).get('dash',{}).get('audio',[])
 if data.get('code')!=0 or not audio:raise ValueError('该分集目前没有可读取的公开音频流')
 choice=min(audio,key=lambda x:abs(x.get('bandwidth',0)-128000));return choice.get('baseUrl') or choice['base_url'],headers

def register_cache(path):
 with LOCK:
  files=read_json(LIBRARY/'sound_cache_files.json',[]);value=str(Path(path).resolve())
  if value not in files:atomic_json(LIBRARY/'sound_cache_files.json',files+[value])

def usage():
 paths={}
 for p in (LIBRARY/'sounds').rglob('*'):
  if p.is_file():paths[p.resolve()]=p.stat().st_size
 for item in read_json(LIBRARY/'imports.json',[]):
  if item.get('kind') in ('bgm','se'):
   p=asset_path(item['url'])
   if p.exists():paths[p.resolve()]=p.stat().st_size
 for level in read_json(LIBRARY/'audio_levels.json',{}).values():
  if level.get('previewUrl'):
   p=asset_path(level['previewUrl'])
   if p.exists():paths[p.resolve()]=p.stat().st_size
 for p in (WORK/'sound-downloads').glob('*'):
  if p.is_file():paths[p.resolve()]=p.stat().st_size
 for name in read_json(LIBRARY/'sound_cache_files.json',[]):
  p=Path(name)
  if p.exists() and p.resolve().is_relative_to(WORK.resolve()):paths[p.resolve()]=p.stat().st_size
 return {'usedBytes':sum(paths.values()),'limitBytes':LIMIT,'files':len(paths),'policy':'selected tracks only; no album downloads; 128 kbps MP3 cache'}

def ensure(identity):
 with LOCK:
  items=read_json(CATALOG,[]);item=next((x for x in items if x['id']==identity),None)
  if not item:raise ValueError('找不到候选音源')
  existing=next((x for x in read_json(LIBRARY/'sounds.json',[]) if x['id']==identity),None)
  if existing and asset_path(existing['url']).exists():return existing
  remote=item.get('downloadUrl');headers={}
  if item.get('bilibili'):remote,headers=resolve_public_video(item['bilibili'])
  if item.get('opentracks'):
   from opentracks import resolve;remote,headers=resolve(item)
  if not remote:raise ValueError('此曲保留为候选目录；当前没有已核验的可下载音源，可导入本地版本进行绑定')
  domain=urlparse(remote).hostname or ''
  if not (domain.endswith(('.vgmtreasurechest.com','.bilivideo.com','.bilivideo.cn')) or domain in ('otologic.jp','viewer.shinycolors.moe','dova-worker.tracks-cid.workers.dev','soundeffect-lab.info')):raise ValueError('音源地址不在已核验的来源范围')
  folder=WORK/'sound-downloads';folder.mkdir(exist_ok=True);raw=folder/(identity+'.source');target=LIBRARY/'sounds/on-demand'/(identity+'.mp3');target.parent.mkdir(exist_ok=True)
  used=usage()['usedBytes'];received=0;normalized=None;committed=False
  try:
   with requests.get(remote,headers=headers,stream=True,timeout=(15,60)) as r:
    r.raise_for_status()
    if 'html' in r.headers.get('Content-Type',''):raise ValueError('音源返回网页，未把它保存成音频')
    with raw.open('wb') as out:
     for chunk in r.iter_content(128*1024):
      received+=len(chunk)
      if received>40_000_000 or used+received*2>LIMIT:raise ValueError('音源超过单曲上限或 1.5 GB 素材空间上限')
      out.write(chunk)
   seconds=probe_audio(raw)
   reserve=int(seconds*(16000+(24000 if item['kind']=='bgm' else 0))*1.08)+131072
   if usage()['usedBytes']+reserve>LIMIT:raise ValueError('压缩和响度缓存会超过 1.5 GB 素材空间上限')
   temp=target.with_suffix('.partial.mp3')
   run(['ffmpeg','-y','-v','error','-i',str(raw),'-vn','-ac','2','-ar','44100','-c:a','libmp3lame','-b:a','128k',str(temp)],capture_output=True)
   seconds=probe_audio(temp);temp.replace(target)
   sound={k:v for k,v in item.items() if k not in ('downloadUrl','available')};sound.update(url=media_url('library','sounds/on-demand/'+target.name),seconds=seconds,available=True,sourceUrl=item.get('sourceUrl') or remote,downloadedAt=time.time(),bytes=target.stat().st_size)
   raw.unlink(missing_ok=True)
   from music import normalize
   if item['kind']=='bgm':
    normalized=normalize(sound['url'])
   if usage()['usedBytes']>LIMIT:raise ValueError('素材与缓存超过 1.5 GB 上限，本次下载未加入素材库')
   sounds=read_json(LIBRARY/'sounds.json',[]);sounds=[s for s in sounds if s['id']!=identity]+[sound];atomic_json(LIBRARY/'sounds.json',sounds)
   if normalized:
    levels=read_json(LIBRARY/'audio_levels.json',{});levels[sound['url']]=normalized;atomic_json(LIBRARY/'audio_levels.json',levels)
   committed=True
   return sound
  finally:
   raw.unlink(missing_ok=True);target.with_suffix('.partial.mp3').unlink(missing_ok=True)
   if not committed:
    target.unlink(missing_ok=True)
    if normalized and normalized.get('previewUrl'):
     cached=asset_path(normalized['previewUrl'])
     if cached.resolve().is_relative_to((WORK/'audio').resolve()):cached.unlink(missing_ok=True);cached.with_name(cached.name+'.json').unlink(missing_ok=True)
