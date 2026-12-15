"""Scoped numeric/text worker used by the existing local workbench API."""
import json,sys
from local_caption_pairs import pairs_for
from semantic_caption_timing import caption_plan,validate_pairs

def plan(line):
 if len(line.get('text',''))>2000 or len(line.get('translation',''))>3000:raise ValueError('台词或译文过长，请先分为自然话轮')
 if not line.get('translation'):raise ValueError('请填写对应的中文字幕')
 if line.get('captionProject'):
  from core import PROJECTS, read_json, safe_id
  identity=safe_id(line['captionProject'])
  project=read_json(PROJECTS/(identity+'.json'), {})
  if project.get('captionAlgorithm')=='v9':
   from caption_v9 import caption_plan as caption_plan_v9
   if not (line.get('audioPlayback') or line.get('audio')):
    return {'captionCues':[],'captionAlignment':None,'status':'waiting-for-reviewed-audio'}
   if not line.get('captionAlignment'):
    saved=next((row for scene in project['scenes'] for row in scene['lines'] if row['id']==line.get('id')), {})
    line={**line,'captionAlignment':saved.get('captionAlignment')}
   cues,alignment=caption_plan_v9(line)
   return {'captionCues':cues,'captionAlignment':alignment,'status':'ready'}
 if not line.get('speechSegments'):return {'captionCues':[],'captionAlignment':None,'status':'waiting-for-reviewed-audio'}
 pairs=line.get('captionAlignment',{}).get('units') or []
 if not pairs or validate_pairs(line,pairs):pairs=pairs_for(line)
 cues,review=caption_plan(line,pairs)
 return {'captionCues':cues,'captionAlignment':{'version':review['version'],'units':pairs,'review':{**review,'pairingSource':'local word/semantic alignment after edit'}},'status':'ready'}

if __name__=='__main__':
 line=json.loads(sys.stdin.buffer.read().decode('utf8'));print(json.dumps(plan(line),ensure_ascii=False))
