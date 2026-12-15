"""Assemble a V10 film from self-audited Fish S2 Pro takes (fish_v10.py produce/retry/repair).

  python -B assemble_fish_v10.py --project <source> --id <film> [--scenes 0 1 2] [--no-render]

Per line: word timings (local ASR), loudness-normalised playback copy, envelope (lip sync),
one speech segment over the take, bilingual caption pairs (reviewed V8 pairs when the text is
unchanged, else local literal alignment) timed to the words. Staging comes from the project
(caption-cued body motion, stage motion, stripe transitions). Renders outputs/<id>.mp4.
"""
import argparse,copy,json,time
from core import CONFIG,PROJECTS,WORK,read_json,atomic_json,media_url,probe_audio
from audio_tools import envelope
from music import normalize
from semantic_caption_timing import caption_plan,validate_pairs
from local_caption_pairs import pairs_for
from performance_audio import qa_request
import make_short_test

CACHE=WORK/'fish-v10'

def words_for(take):
 path=CACHE/'words'/(take['file']+'.json')
 if path.exists():return read_json(path)
 q=qa_request('/check',{'name':take['file'],'text':take['text'],'expectedReading':take['text']},300)
 words=q.get('wordTimes') or [];path.parent.mkdir(exist_ok=True);atomic_json(path,words);return words

def voice_line(line,take,v8_pairs):
 from core import asset_path
 path=asset_path(take['audio']);duration=probe_audio(path);words=words_for(take)
 level=normalize(take['audio'],'voice')
 line.update(audio=take['audio'],audioPlayback=level['previewUrl'],audioDuration=duration,audioProvider='fish',audioModel='s2.1-pro-free',
  audioVoiceCharacter=line.get('voiceCharacter') or line['speaker'],audioSourceRevision='v10-fish-s2pro',audioFingerprint=take['file'].rsplit('.',1)[0],
  audioInputLufs=level['inputLufs'],audioTargetLufs=level.get('targetSourceLufs'),envelope=envelope(path),voiceProvider='fish',
  speechSegments=[{'start':0,'end':duration,'text':line['text'],'audio':take['audio'],'timingWords':words}],
   fishTake={'request':take['request'],'variant':take['variant'],'take':take.get('take'),'speed':take.get('speed'),'audit':take['audit']})
 # Keep auto's emotional selection metadata through both assembly and revoice.
 for key in ('tagRung','family','fit','tagsBy','baseFishText','tagsVersion','emotionDropped'):
  if key in take:line['fishTake'][key]=copy.deepcopy(take[key])
 line['duration']=duration+float(line.get('postGap',0))
 for k in ('captionCues','captionAlignment','speechPreflight'):line.pop(k,None)
 pairs=v8_pairs.get((line['speaker'],line['text'],line.get('translation')))
 origin='V8 reviewed pairing'
 if not pairs or validate_pairs(line,pairs):pairs=pairs_for(line);origin='local literal token and semantic-anchor alignment'
 cues,review=caption_plan(line,pairs)
 line['captionCues']=cues;line['captionAlignment']={'version':review['version'],'units':pairs,'review':{**review,'pairingSource':origin,'retimedFor':'v10-fish'}}

def load_v8_pairs():
 source=CONFIG.get('legacy_projects', {}).get('captionPairProject')
 if not source:return {}
 v8=read_json(PROJECTS/f'{source}.json',{'scenes':[]})
 return {(l['speaker'],l['text'],l.get('translation')):(l.get('captionAlignment') or {}).get('units') for s in v8['scenes'] for l in s['lines'] if (l.get('captionAlignment') or {}).get('units')}

def revoice_line(project,line_id,take):
 for scene in project['scenes']:
  for line in scene['lines']:
   if line['id']==line_id:
    voice_line(line,take,load_v8_pairs());return line
 raise ValueError('找不到台词：'+str(line_id))

def main():
 a=argparse.ArgumentParser();a.add_argument('--project',required=True);a.add_argument('--id',required=True);a.add_argument('--variant',default='break')
 a.add_argument('--takes');a.add_argument('--scenes',type=int,nargs='*');a.add_argument('--no-render',action='store_true');a.add_argument('--allow-stage-issues');a=a.parse_args()
 p=copy.deepcopy(read_json(PROJECTS/f'{a.project}.json'));takes=read_json(CACHE/(a.takes or f'{a.project}-{a.variant}-final.json'),{})
 v8_pairs=load_v8_pairs()
 if a.scenes is not None:p['scenes']=[p['scenes'][i] for i in a.scenes]
 p.update(id=a.id,title=CONFIG.get('legacy_projects', {}).get('fishAssemblyTitle',p['title']+' · Fish'),revisionOf=a.project,updatedAt=time.strftime('%Y-%m-%dT%H:%M:%S'))
 report={'voiced':0,'missingTake':[],'captionErrors':{},'flaggedTakes':[]}
 for scene in p['scenes']:
  for line in scene['lines']:
   if line.get('lockedAudio') or not line.get('text'):continue
   take=takes.get(line['id'])
   if not take:report['missingTake'].append(line['id']);continue
   if not take['audit']['passed']:report['flaggedTakes'].append({'id':line['id'],'speaker':line['speaker'],'issues':take['audit']['issues']})
   try:voice_line(line,take,v8_pairs);report['voiced']+=1
   except Exception as e:report['captionErrors'][line['id']]=str(e)[:200];print('CAPTION',line['id'],str(e)[:160],flush=True)
  print('SCENE',scene['name'][:24],flush=True)
 atomic_json(PROJECTS/f'{a.id}.json',p);atomic_json(WORK/f'{a.id}-assembly.json',report)
 from emotion_fish import preserve_emotional_candidate
 included={l['id'] for s in p['scenes'] for l in s['lines'] if not l.get('lockedAudio')}
 for lid,take in takes.items():
  if lid in included:preserve_emotional_candidate(a.id,take,take.get('attempts',[]))
 print('ASSEMBLED',json.dumps({k:(v if isinstance(v,int) else len(v)) for k,v in report.items()}),flush=True)
 if not a.no_render:make_short_test.render(p,allow_stage_issues=a.allow_stage_issues)

if __name__=='__main__':main()
