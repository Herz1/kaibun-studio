"""Music follows dramatic turns; no songs with vocals under dialogue."""
from core import CONFIG, LIBRARY,PROJECTS,WORK,OUTPUTS,read_json,atomic_json,asset_path

QUIET={'mano','hiori','kiriko','rinze','tenka','chiyuki','toru','mikoto','haruki','hana'}
DEFENSIVE={'mamimi','yuika','juri','fuyuko','madoka','nichika','luca'}

def build_plan(project):
 sounds={s['id']:s for s in read_json(LIBRARY/'sounds.json',[]) if s.get('url') and asset_path(s['url']).exists()}
 def source(identity):
  if identity not in sounds:raise ValueError('Selected soundtrack is not local: '+identity)
  return sounds[identity]['url']
 plan=[]
 for number,scene in enumerate(project['scenes']):
  who=scene.get('parallelBranch');cues=[];effects=[]
  if scene['id']=='title-card':base='gal-wa2-komorebi'
  elif not who:base='game-bgm-012' if number==1 else 'gal-mo2-swallow'
  elif who in DEFENSIVE:base='game-bgm-001' if number%2 else 'gal-clannad-tea'
  elif who in QUIET:base=['gal-shell-lilac','gal-wa2-piano','gal-mahoyo-afternoon'][number%3]
  else:base='game-bgm-001'
  lines=[l for l in scene['lines'] if l.get('text') and not l.get('lockedAudio')]
  peak=next((l for l in lines if l.get('phase')==1),None)
  reveal=next((l for l in lines if l.get('phase')==2),None)
  if who and peak and who not in QUIET:
   tension='gal-shell-thin-purple' if number%3==0 else 'game-bgm-011'
   if peak['id']==lines[0]['id']:base=tension
   else:cues.append({'lineId':peak['id'],'url':source(tension),'soundId':tension,'offset':.35,'volume':.25,'reason':'强撑失效后才进入情绪铺垫'})
  if who and reveal:
   warm=['gal-wa2-komorebi','gal-mo2-swallow','game-bgm-015','gal-clannad-tea'][number%4]
   if who in QUIET:warm='gal-wa2-piano' if number%3==0 else 'gal-wa2-komorebi'
   first=reveal.get('speechSegments',[{}])[0];offset=min(3.0,max(.8,float(first.get('end',1.05))+.28))
   cues.append({'lineId':reveal['id'],'url':source(warm),'soundId':warm,'offset':offset,'volume':.25,'reason':'先留出惊讶的第一反应，再转为释然与拌嘴的气氛'})
   if who in {'meguru','kogane','yuika','kaho','chiyoko','asahi','hinana','nichika'}:effects.append({'lineId':reveal['id'],'url':source('oto-question'),'offset':max(.15,offset-.45),'volume':.18,'maxSeconds':.65,'reason':'轻微疑惑反应，避开第一声反问'})
  if who and number%4==0 and lines:effects.append({'lineId':lines[0]['id'],'url':source('game-se-0327'),'offset':-.85,'volume':.17,'maxSeconds':.65,'reason':'背景空拍中的场景过渡'})
  if who:
   sleeve=next((l for l in reversed(lines) if '袖' in l['text']),None)
   if sleeve:effects.append({'lineId':sleeve['id'],'url':source('game-se-0220'),'offset':max(.1,float(sleeve.get('audioDuration',2))-.45),'volume':.1,'maxSeconds':.5,'reason':'抓住衣袖时的轻微衣料声'})
  elif number==1 and lines:effects.append({'lineId':lines[0]['id'],'url':source('game-se-0100'),'offset':-.3,'volume':.22,'maxSeconds':.7,'reason':'书面道具的纸张细节'})
  plan.append({'sceneId':scene['id'],'bgm':source(base),'bgmId':base,'bgmVolume':.25,'musicCues':cues,'soundCues':effects,'se':None})
 return plan

def apply_music(project):
 plan=build_plan(project);by_id={x['sceneId']:x for x in plan}
 for scene in project['scenes']:scene.update({k:v for k,v in by_id[scene['id']].items() if k!='sceneId'})
 project['continuousMusic']=True
 atomic_json(LIBRARY/'v6_music_plan.json',plan)
 return project

if __name__=='__main__':
 import argparse
 from core import safe_id
 parser=argparse.ArgumentParser()
 parser.add_argument('project',nargs='?',default=CONFIG.get('legacy_projects', {}).get('musicPlanSource'))
 args=parser.parse_args()
 if not args.project:parser.error('provide a project ID')
 p=read_json(PROJECTS/f'{safe_id(args.project)}.json')
 if p is None:parser.error('project not found')
 plan=build_plan(p);atomic_json(LIBRARY/'v6_music_plan.json',plan)
 print('Scenes:',len(plan),'music events:',sum(1+len(s['musicCues']) for s in plan),'SFX cues:',sum(len(s['soundCues']) for s in plan))
