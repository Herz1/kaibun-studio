"""Compile a bilingual script using the existing staging and voice directions."""
import copy
from director import make_project
from delivery_director import apply_delivery
from memory_delivery import annotate_line,select_references,memory
import make_short_test


def prepare(text,identity,*,style_preset=None):
 p=make_project(text,identity,style_preset=style_preset);p.update(id=f'{identity}-v10',title=p.get('title','')+' · V10')
 if p.get('stylePreset')=='narcissuu':return p,[]
 ensemble=p.get('dialogueStyle',{}).get('theme')=='gal_pill'
 apply_delivery(p);rule=make_short_test.STAGING['cued']
 p['performancePlugin']={**p.get('performancePlugin',{}),'version':'performance-link-5.0','microActing':True,'characterActing':True,**rule['plugin']}
 skipped=[]
 for scene in p['scenes']:
  if not ensemble:scene.update(copy.deepcopy(rule['scene']))
  for c in scene.get('cast',[]):c.update(rule['cast'])
  previous=None
  for line in scene['lines']:
   if line.get('lockedAudio') or not line.get('text'):continue
   if ensemble:
    # The continuous script already carries explicit voice directions. Keep
    # its Fish route and the seamless focus-window staging through preparation.
    line.update(voiceProvider='fish',speechPhrasing='phrase-v10',referencePolicy='fixed-pack')
    if not memory(line['speaker']):skipped.append(line['speaker'])
    continue
   if not memory(line['speaker']):skipped.append(line['speaker']);continue
   line.update(voiceProvider=p['ttsProvider'],speechPhrasing='phrase-v10',referencePolicy='fixed-pack')
   annotate_line(line,scene);line['speechReferences']=select_references(line)
   line['preGap']=1.25 if previous and line['speaker']!=previous else 0;previous=line['speaker']
 return p,sorted(set(skipped))
