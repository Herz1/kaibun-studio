"""以本地索引建视图，补素材请求按作品和场去重。"""
import json
from contextlib import nullcontext
import re
import time
from collections import Counter
from pathlib import Path
import bgm_plan
import core
from kbs.sb import model
from kbs.pipeline.graph import digest

SOURCES={'backgrounds.json':'background','sounds.json':'se','outfits.json':'outfit',
         'silhouettes.json':'silhouette','shared/manifest.json':'shared','game-bg/map.json':'game-bg'}


def manifest(root, *, persist=True):
    library=root/'library'
    cache=library/'manifest.json'
    stamp=library/'manifest-sources.json'
    shared=sorted(p for p in (library/'shared').glob('*/*') if p.suffix.lower() in ('.png','.jpg','.jpeg','.webp'))
    files=[library/name for name in SOURCES]+shared
    native=root==core.ROOT
    if native:
        files.append(core.SOURCE/'corpus/stand/source/spine_manifest.json')
    signature=digest(3,[(str(p),p.stat().st_mtime_ns,p.stat().st_size) for p in files if p.is_file()])
    with (model.mutex(library_lock(library)) if persist else nullcontext()):
        if cache.exists() and model.read(stamp)==signature:
            return model.read(cache)
        entries=[]
        def add(identity,kind,row):
            url=row.get('url','')
            path=row.get('path','')
            if url.startswith('/media/library/'):
                path=url.removeprefix('/media/')
            elif url.startswith('/media/'):
                from core import MOUNTS
                from urllib.parse import unquote
                mount,_,relative=unquote(url[7:]).partition('/')
                path=str(MOUNTS[mount]/relative) if mount in MOUNTS else ''
            elif path and not Path(path).is_absolute() and not path.startswith('library/'):
                path='library/'+path
            tags=[*row.get('tags',[]),row.get('name',''),row.get('originalFilename','')]
            mood=row.get('mood') or (row.get('audioClassification') or {}).get('label') or []
            entries.append(dict(id=identity,kind=kind,path=path,url=url,tags=list(dict.fromkeys(filter(None,tags))),
                                mood=[mood] if isinstance(mood,str) else mood,source=row.get('source') or row.get('origin') or '',
                                addedBy=row.get('addedBy') or row.get('by') or 'library'))
        for name,kind in SOURCES.items():
            data=core.outfits() if native and kind=='outfit' else model.read(library/name,[])
            for key,row in (data.items() if isinstance(data,dict) else ((r['id'],r) for r in data)):
                if kind=='game-bg':
                    if row.get('gameBg'):
                        add('game-bg-'+row['gameBg'],kind,{**row['source'],'by':row.get('by')})
                else:
                    if kind=='outfit' and not row.get('available',True):
                        row={**row,'url':''}
                    add(key,row.get('kind',kind),row)
        known={e['path'] for e in entries}
        for p in shared:
            rel=p.relative_to(root).as_posix()
            if rel not in known:
                kind='background' if p.stem.startswith('bg_') else next(
                    (k for k in ('cg','prop','silhouette','background') if p.stem.startswith(k)), 'shared')
                add(p.stem,kind,dict(url='/media/'+rel,name=p.stem,source=p.parent.name))
        if persist:
            model.write(cache,entries)
            model.write(stamp,signature)
        return entries


def library_lock(library):
    library.mkdir(exist_ok=True,parents=True)
    return library/'.index.lock'


def requests(root,opened=False):
    p=root/'library/requests.jsonl'
    with model.mutex(library_lock(p.parent)):
        rows={r['id']:r for r in (map(json.loads,p.read_text('utf-8').splitlines()) if p.exists() else [])}
    return [r for r in rows.values() if not opened or r['status']=='open']


def request(folder,sid,kind,want,why):
    root=folder.parent.parent
    identity=digest(folder.name,sid,kind,want)[:16]
    with model.mutex(library_lock(root/'library')):
        if any(r['id']==identity for r in requests(root,True)):
            return identity
        row=dict(id=identity,at=time.time(),production=folder.name,scene=sid,kind=kind,want=want,why=why,status='open')
        with (root/'library/requests.jsonl').open('a',encoding='utf-8') as out:
            out.write(json.dumps(row,ensure_ascii=False)+'\n')
    return identity


def background(entries,hint,root=None):
    words=re.findall(r'[\w]+',hint.lower())
    def score(row):
        label=' '.join([row['id'],*row['tags']]).lower()
        return sum(len(w) for w in words if w in label)+sum(1 for w in words for i in range(len(w)-1) if w[i:i+2] in label)
    pool=[r for r in entries if r['kind']=='background' and r['url'] and (root is None or (root/r['path']).is_file())]
    best=max(pool,key=score,default=None)
    return best['url'] if best and score(best)>0 else ''


def tracks(entries,mood,sb):
    from kbs.rules.resolve import music
    uses=Counter(music(sb).values())
    pool=bgm_plan.pool()
    aliases=model.read(Path(__file__).with_name('router_phrases.json'))['moods']
    mood=next((key for key,words in aliases.items() if any(w in mood for w in words)),mood)
    normalized=bgm_plan.scene_mood({'mood':mood})
    def rank(row):
        if mood=='tense':
            return sum(4 for t in row['tags']+row['mood'] if any(w in t for w in ('紧张','急促','緊張','慌张')))
        return bgm_plan.score(pool.get(row['id'],row),'warm' if mood=='gentle' else normalized)
    found=[dict(r,uses=uses[r['url']]+uses[r['id']],score=rank(r)) for r in entries
           if r['kind']=='bgm' and r['url'] and r['id'] in pool]
    return sorted((r for r in found if r['score']>0),key=lambda r:(r['uses'],-r['score'],r['id']))


class MissingAsset(ValueError):
    def __init__(self,kind,want,location=None):
        self.kind,self.want,self.location=kind,want,location
        super().__init__('素材未入库 '+want + (' ('+location+')' if location else ''))


def director_value(path,value,lookup,missing=None):
    """套用分镜前把素材 ID 还原为本机 URL，整对象与子字段采用同一规则。"""
    if isinstance(value,dict):
        return {k:director_value([*path,k],v,lookup,missing) for k,v in value.items()}
    if isinstance(value,list):
        return [director_value([*path,str(i)],v,lookup,missing) for i,v in enumerate(value)]
    if not isinstance(value,str):
        return value
    leaf=path[-1]
    if path[-2:]==['set','background'] or leaf=='afterBackground':
        kinds=('background','game-bg')
    elif path[-2:]==['music','bgm']:
        if not value:
            return value
        kinds=('bgm',)
    elif 'overlay' in path and (leaf in ('cg','prop') or leaf=='url'):
        kinds=('cg','prop','silhouette','background','shared')
    elif path[-2:]==['overlay','silhouette'] or path[0]=='cast' and leaf=='visual' and value.startswith('silhouette:'):
        kinds=('silhouette',)
    elif 'stage' in path and leaf=='outfit':
        kinds=('outfit',)
    elif 'sfx' in path and leaf in ('url','id','soundId'):
        kinds=('se',)
    else:
        return value
    identity=value.removeprefix('silhouette:') if kinds==('silhouette',) else value
    if not identity.strip():
        raise ValueError('素材 ID 不能为空 ('+'/'.join(path)+')')
    row=lookup.find(identity,kinds)
    if not row:
        error=MissingAsset(kinds[0],identity,location='/'.join(path))
        if missing is None:
            raise error
        missing.append(error)
        return value
    if kinds in (('silhouette',),('outfit',)):
        return value
    return row['id'] if leaf in ('id','soundId') else row['url']
