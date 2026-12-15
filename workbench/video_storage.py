"""Validated compact exports and bounded removal of generated history only."""
import hashlib
import json
from core import CONFIG, OUTPUTS, WORK, PROJECTS, read_json, atomic_json, media_url, run

def inspect(path):
    return json.loads(run(['ffprobe','-v','error','-show_streams','-show_format','-show_chapters','-of','json',str(path)],capture_output=True).stdout)

def register(project,path):
    info=inspect(path);video=next(s for s in info['streams'] if s['codec_type']=='video')
    value={'projectId':project['id'],'title':project['title'],'url':media_url('outputs',path.name),'name':path.name,'seconds':float(info['format']['duration']),'bytes':path.stat().st_size,'width':video['width'],'height':video['height'],'frames':video.get('nb_frames'),'verified':True}
    index=read_json(OUTPUTS/'videos.json',[]);index=[v for v in index if v['url']!=value['url']];index.append(value)
    stale=[v for v in index if v['projectId']==project['id'] and v.get('verified')][:-2]
    for old in stale:
        target=(OUTPUTS/old['name']).resolve()
        if target.is_relative_to(OUTPUTS.resolve()) and target.suffix=='.mp4':target.unlink(missing_ok=True)
        index.remove(old)
    atomic_json(OUTPUTS/'videos.json',index);return value

def clean_history(keep_names):
    root=OUTPUTS.resolve();keep=set(keep_names);removed=[]
    # Only generated videos in this project's outputs. Source videos and all scripts,
    # images, credentials, models, project snapshots and audio recordings are untouched.
    prefixes = ('demo-', 'revision-', 'verification-', 'performance-link-sample-', 'performance-codec-sample-')
    prefixes += tuple(CONFIG.get('legacy_projects', {}).get('videoCleanupPrefixes', ()))
    for path in OUTPUTS.glob('*.mp4'):
        if path.name in keep:continue
        if not path.resolve().is_relative_to(root):raise ValueError('Cleanup target escaped outputs')
        if not path.name.startswith(prefixes):continue
        removed.append({'path':str(path),'bytes':path.stat().st_size});path.unlink()
    previous=read_json(WORK/'video-history-cleanup.json',{});runs=previous.get('runs',[])
    if previous.get('removed') and not runs:runs=[{'kept':previous.get('kept',[]),'removed':previous['removed'],'freedBytes':previous.get('freedBytes',0)}]
    current={'kept':sorted(keep),'removed':removed,'freedBytes':sum(p['bytes'] for p in removed)}
    runs.append(current)
    atomic_json(WORK/'video-history-cleanup.json',{**current,'runs':runs,'totalFreedBytes':sum(r['freedBytes'] for r in runs)})
    return sum(p['bytes'] for p in removed)

def clean_render_pcm(folder):
    folder=folder.resolve()
    if not folder.is_relative_to((WORK/'jobs').resolve()):raise ValueError('Invalid render-cache directory')
    removed=[]
    for path in folder.rglob('*.wav'):
        if not path.resolve().is_relative_to(folder):raise ValueError('Render-cache target escaped job directory')
        removed.append({'name':str(path.relative_to(folder)),'bytes':path.stat().st_size});path.unlink()
    atomic_json(folder/'pcm-cleanup.json',{'files':removed,'freedBytes':sum(x['bytes'] for x in removed)})
