"""Place visible gestures on sentence turns and inside longer subtitle holds."""
from collections import Counter, defaultdict
import json
import subprocess

from core import ROOT


def screen_pages(lines, limit):
    # Use F2's actual sentence segmentation and its map from saved word timings.
    # Node only imports a pure function; it does not start a browser.
    js = """
import {visiblePages} from './narcissuu-motion.mjs';
let raw=''; for await(const part of process.stdin) raw+=part;
const {lines,limit}=JSON.parse(raw);
const result=lines.map(line=>visiblePages(line,limit));
console.log(JSON.stringify(result));
"""
    fields=('text','translation','audioDuration','duration','captionCues')
    data=[{k:l[k] for k in fields if k in l} for l in lines]
    proc=subprocess.run(['node','--input-type=module','-e',js], cwd=ROOT, check=True,
                        input=json.dumps(dict(lines=data,limit=limit)), encoding='utf8',capture_output=True)
    return json.loads(proc.stdout)


def plan_actions(project, scene, starts, seconds):
    plugin=project['performancePlugin']
    lines=scene['lines']
    pages=screen_pages(lines,project['dialogueStyle'].get('pageMaxChars',30))
    target=round(seconds*plugin.get('actionRate',sum(plugin['targetActionsPerMin'])/2)/60)
    on_turn=[]
    inside=[]
    for i,(line,visible) in enumerate(zip(lines,pages)):
        if (line.get('skipTts') or 'actingCues' in line or line.get('fieldSources',{}).get('captionCues')!='preset:narcissuu'
                or not any(a['character']==line['speaker'] for a in line.get('activeCast',[]))):
            continue
        silhouette=next((a for a in line['activeCast'] if a['character']==line['speaker']
                         and a.get('silhouette')),None)
        for j,page in enumerate(visible):
            begin,end=page['start'],min(page['end'],line.get('audioDuration',line['duration']))
            if silhouette and (begin!=0 or line.get('actorCues')):
                continue
            on_turn.append((starts[i]+begin,i,j,0))
            n=len(page['text'])
            if silhouette or n<2 or end-begin<2.0:
                continue
            # Split on a real glyph boundary; interpolation within the timed
            # sentence leaves the frontend's visible page start/end untouched.
            cut=max(1,min(n-1,round(n*plugin.get('midPageFraction',.35))))
            at=begin+(page['end']-begin)*cut/n
            if begin+.55 <= at <= end-.55:
                inside.append((starts[i]+at,i,j,cut))
    selected=[]
    per_line=Counter()
    def take(pool,count):
        for k in range(count):
            ideal=(k+.5)*seconds/count
            allowed=[p for p in pool if per_line[p[1]]<3 and
                     all(abs(p[0]-other[0])>=.6 for other in selected)]
            if not allowed:
                break
            point=min(allowed,key=lambda p:abs(p[0]-ideal))
            selected.append(point)
            per_line[point[1]]+=1
    take(on_turn,round(target*plugin['syncWithCaptionRatio']))
    take(inside,target-len(selected))
    take(on_turn,target-len(selected))
    points=defaultdict(dict)
    for at,i,j,cut in selected:
        points[i,j][cut]=at
    actions=[]
    for i,(line,visible) in enumerate(zip(lines,pages)):
        if not per_line[i]:
            continue
        cues=[]
        acting=[]
        for j,page in enumerate(visible):
            events=points[i,j]
            n=len(page['text'])
            bounds=sorted({0,n,*events})
            for a,b in zip(bounds,bounds[1:]):
                def time_at(k):
                    return round(page['start']+(page['end']-page['start'])*k/n,3)
                if a in events:
                    intent={'sad':'concern','happy':'soft','surprised':'reveal','shy':'affection',
                            'angry':'defensive','thinking':'concern'}.get(line['emotion'],'neutral')
                    cue=dict(cue=len(cues),intent=intent,note='句中反应' if a else '随整句字幕起势')
                    if intent=='neutral':
                        cue['motion']=('wait2','wait3','wait')[len(actions)%3]
                    acting.append(cue)
                    actor=next(a for a in line['activeCast'] if a['character']==line['speaker'])
                    if actor.get('silhouette'):
                        line['actorCues']=[dict(character=line['speaker'],fromY=actor['y']-.012,
                            toY=actor['y'],duration=.48,source='narcissuu-silhouette')]
                        line['fieldSources']['actorCues']='preset:narcissuu'
                    actions.append(dict(lineId=line['id'],actor=line['speaker'],cue=len(cues),
                                        offset=time_at(a),at=round(starts[i]+time_at(a),3),
                                        synced=not a,intent=intent))
                cues.append(dict(text=page['text'][a:b],start=time_at(a),end=time_at(b)))
        line['captionCues']=cues
        line['actingCues']=acting
        line['fieldSources']['actingCues']='preset:narcissuu'
    return actions


def finalize_actions(project, indexes=None):
    from director_tools import plans
    if not project.get('performancePlugin',{}).get('actionRate'):
        return
    selected=[i for i in (range(len(project['scenes'])) if indexes is None else indexes)
              if project['scenes'][i].get('fieldSources',{}).get('actionPlan')=='preset:narcissuu']
    if not selected:
        return
    for report in plans(project,selected,tune=True):
        scene=project['scenes'][report['index']]
        for line,cues in zip(scene['lines'],report['acting']):
            if line.get('fieldSources',{}).get('actingCues')=='preset:narcissuu':
                line['actingCues']=cues
        scene['actionPlan']=[dict(lineId=e['lineId'],actor=e['actor'],motion=e['name'],
                                  at=round(e['at'],3),offset=round(e['offset'],3),
                                  synced=e['captionAligned'],reason=e['reason']) for e in report['events']]
    if project['performancePlugin'].get('retimeV2'):
        from narcissuu_motion_v2 import trim_repeated_silhouettes
        trim_repeated_silhouettes(project, selected)

