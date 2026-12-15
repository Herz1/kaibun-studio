"""Mood-based BGM plan for a whole project: every scene phase gets a track by emotion, with variety.

Phases per idol branch (as built by director.arrange_music): opening (scene bgm) -> sad turn (musicCues[0])
-> relief after the misunderstanding clears (musicCues[1]). Prologue / title / epilogue have one phase.
Aim for light drama with quieter sad turns and vary the tracks across scenes.

Pool = downloaded library tracks (library/sounds.json) + OpenTracks candidates (downloaded on demand).
  python -B bgm_plan.py plan --project <id> [--out work/director/bgm-plan.json]   # writes a director sheet
"""
import argparse,json,re,sys
from core import LIBRARY,read_json,atomic_json,PROJECTS

MOODS={'comic':['轻快搞笑','滑稽','可爱','轻快','活力明快'],'cute':['可爱','轻快','明亮','日常轻快'],'daily':['日常轻松','日常轻快','日常','轻快','明亮'],
 'sad':['悲伤钢琴','悲伤抒情','切ない','寂寞','温柔'],'relief':['温柔释然','温馨释然','温馨','治愈','温柔','释然'],'warm':['温馨浪漫','温馨','温柔','治愈','温馨释然']}
DARK=['暗い','恐ろしい','絶望','悪意','和風','民族系','壮大','激しい','ﾛｯｸ','騒々しい','不気味','ﾎﾗｰ','ｼﾘｱｽ','緊張感','冷たい','紧张严肃','紧张','可疑','严肃']
AVOID={'sad':['紧张','可疑','严肃','慌张'],'relief':['紧张','可疑','悲伤'],'comic':['悲伤','悲伤抒情','紧张'],'cute':['悲伤','紧张'],'daily':['悲伤','紧张'],'warm':['紧张','可疑']}
OPENING=['comic','daily','cute']   # rotated across branches for variety
MAX_USES=2;WINDOW=3
BANNED_LONG_DARK={'ot-8333','ot-7578'}
ENSEMBLE_PREFERRED={
 'daily':['game-bgm-001','gal-clannad-tea','gal-mahoyo-afternoon','gal-wa2-komorebi'],
 'comic':['game-bgm-012','gal-clannad-tea','gal-mahoyo-afternoon'],
 'cute':['gal-clannad-tea','game-bgm-001'],
 'sad':['gal-wa2-piano','gal-shell-white-memory','gal-clannad-town','gal-shell-thin-purple','ks-painful-history'],
 'relief':['gal-shell-relief','gal-mo2-rain-clear','gal-clannad-town','ks-comfort'],
 'warm':['gal-shell-white-memory','gal-clannad-town','gal-shell-lilac','gal-wa2-komorebi','ks-wiosna']}


def scene_mood(scene):
 explicit=scene.get('mood')
 if explicit in MOODS:return explicit
 hint=' '.join(str(scene.get(k,'')) for k in ('mood','bgmHint','name','stagingNotes'))
 for pattern,mood in [('释然|雨过|雨停|放晴|解开|和解|relief','relief'),('尾声|烛光|温馨|暖|依偎|warm','warm'),('独白|回忆|心事|孤独|低落|悲伤|停电|台风|sad','sad'),('可爱|撒娇|cute','cute'),('乌龙|混乱|争抢|闹剧|搞笑|comic','comic')]:
  if re.search(pattern,hint,re.I):return mood
 return 'daily'


def tags_of(s):
 t=list(s.get('tags') or [])+list(s.get('keywords') or [])
 lab=(s.get('audioClassification') or {}).get('label')
 if lab:t.append(lab)
 return t


def pool():
 have={s['id']:s for s in read_json(LIBRARY/'sounds.json',[]) if s.get('kind')=='bgm' and s.get('available',True) and not s.get('jingle') and (s.get('seconds') or 0)>=60}
 for c in read_json(LIBRARY/'sound_candidates.json',[]):
  if c.get('category')=='opentracks' and c['id'] not in have and (c.get('seconds') or 0)>=60:have[c['id']]=c
 return {sid:s for sid,s in have.items() if sid not in BANNED_LONG_DARK}


def score(s,mood):
 t=tags_of(s);want=MOODS[mood]
 sc=sum((len(want)-i)*2 for i,w in enumerate(want) if w in t)-sum(3 for a in AVOID[mood] if a in t)
 if any(d in t for d in DARK):sc-=8 if mood in ('sad','relief','warm','daily','cute') else 3
 if mood in ('sad','relief','warm') and (s.get('category')=='galgame-music' or 'Galgame纯音乐' in t or s['id'].startswith('gal-')):sc+=3   # Narcissuu uses galgame OSTs for emotional turns
 if mood in ('comic','daily','cute') and s.get('category')=='opentracks':sc+=1
 if '需试听' in t:sc-=1
 return sc


def music_family(track):
 category = track.get('category','')
 if category in ('opentracks','dova') or track['id'].startswith('ot-'):
  return 'opentracks'
 if category == 'game-music' or track['id'].startswith(('game-bgm','sc-bgm')):
  return 'sc'
 return 'galgame'


def preset_pick(tracks, mood, scene_index, history, limits, blind, *, fmt='story', phase='middle'):
 """Count separate entries into a theme. Continuing under another actor is one use."""
 from narcissuu_music import probabilities, training_counts
 frequency = probabilities(training_counts(),fmt,phase,mood)
 grouped = {}
 for row in tracks:
  if row.get('kind')!='bgm' or not row.get('url') or row.get('available') is False or row.get('silent') or row.get('jingle'):
   continue
  if row['id'] in BANNED_LONG_DARK or 'ED' in (row.get('tags') or []) or (blind and row.get('onlyInHoldout')):
   continue
  family = music_family(row)
  uses = history.get(row['url'],[])
  if len(uses)>=limits.get(family,2) or (uses and scene_index-uses[-1]<3):
   continue
  verified = row.get('verified') is True
  tier = 0 if verified else 1 if row.get('narcissuuUsage') else 3 if family=='opentracks' else 2
  rank = (-frequency[row['id']],tier,len(uses),row['id'])
  if row['id'] not in grouped or rank < grouped[row['id']][0]:
   grouped[row['id']] = (rank,row)
 if not grouped:
  raise ValueError(f'第 {scene_index+1} 场没有可用本地曲目（{mood}）')
 row=min(grouped.values(),key=lambda pair:pair[0])[1]
 history.setdefault(row['url'],[]).append(scene_index)
 return row


def bubble_sound():
 """Original short rising bubble for libraries without a verified transition pop."""
 import math, struct, wave, os, uuid
 from core import WORK,media_url
 path=WORK/'audio'/'narcissuu-bubble-v1.wav'
 if not path.is_file():
  temp=path.with_suffix('.'+uuid.uuid4().hex+'.wav')
  with wave.open(str(temp),'wb') as stream:
   stream.setparams((1,2,24000,0,'NONE',''))
   stream.writeframes(b''.join(struct.pack('<h',round(19000*min(1,t/.012)*math.exp(-9*t)*
                      math.sin(2*math.pi*(480*t+690*t*t)))) for n in range(13200) for t in [n/24000]))
  os.replace(temp,path)
 return media_url('audio',path.name)


def direct_narcissuu(project, sounds):
 from core import asset_path, timeline
 from narcissuu_preset import defaults
 from narcissuu_music import mood_of, position
 tracks=[r for r in sounds if r.get('url') and asset_path(r['url']).is_file()]
 by_url={r['url']:r for r in tracks}
 by_id={r['id']:r for r in tracks}
 audio=project['audio']
 ensemble=project['format']=='ensemble28'
 blind=project.get('blind',False)
 entries,total=timeline(project)
 history={}
 previous=None
 playing=None
 started=0
 for i,scene in enumerate(project['scenes']):
  rows=[r for r in entries if r['scene']==i]
  if scene.get('titleLine'):
   defaults(scene,{'musicMuted':True})
   continue
  unit=scene.get('unit')
  def pick(j):
   start=rows[j]['start']
   context=''.join(r['data']['translation'] for r in rows[j:] if r['start'] <= start+15)
   mood=scene.get('mood') or mood_of(context,scene_mood(scene))
   alternatives=[t for t in tracks if not playing or t['url']!=playing['url']]
   return preset_pick(alternatives,mood,i,history,audio['bgmMaxUses'],blind,
                      fmt=project['format'],phase=position(start,total)),mood
  if 'bgm' in scene:
   playing=by_url.get(scene['bgm'])
   if blind and playing and playing.get('onlyInHoldout'):
    raise ValueError('台本指定了盲测排除曲')
   if playing:history.setdefault(playing['url'],[]).append(i)
   started=rows[0]['start']
  elif not playing or (ensemble and previous!=unit):
   playing,_=pick(0)
   defaults(scene,{'bgm':playing['url'],'bgmId':playing['id']})
   started=rows[0]['start']
  elif ensemble:
   defaults(scene,{'bgm':playing['url'],'bgmId':playing['id']})
  previous=unit
  effects=[]
  if audio['transitionSeEnabled'] and (scene['transition']['type'] in ('rainbow_wipe','clock_interlude')
                                       or i and project['scenes'][i-1].get('titleLine')):
   pop=next((s['url'] for s in tracks if s['kind']=='se' and re.search('气泡|bubble|ポップ',s['name'],re.I)),None)
   effects.append({'url':pop or bubble_sound(),'offset':0,'volume':audio['seVolume'],'maxSeconds':.55,'category':'转场','reason':'片头或大场切入'})
  last_effect={}
  cues=[]
  for j,entry in enumerate(rows):
   line=entry['data'];at=entry['start'];zh=line['translation']
   if not ensemble and j and 'musicCues' not in scene:
    previous_line=rows[j-1]['data']
    reveal=bool(previous_line.get('highlight') or re.search('真相是|実はね|正体は',previous_line['text']+previous_line['translation']))
    elapsed=at-started
    if (reveal and elapsed>35) or (elapsed>=65 and (elapsed>=80 or re.search('！？|[!?？]{2}|谢谢|放心',zh))):
     playing,mood=pick(j)
     cue={'lineId':line['id'],'url':playing['url'],'soundId':playing['id'],'reason':mood}
     if reveal:cue.update(hardCut=True,stopBefore=min(15,max(4,previous_line['duration'])))
     cues.append(cue);started=at
   # Ensemble transitions are quiet. Reserve Foley for an actual, audible beat.
   if ensemble:
    # N3 R20–21: a normal unit handoff stays quiet. One explicit finale
    # action can break that pattern; a partial compilation need not have one.
    rules = [('拔出.*[刀剑]|拔刀|挥刀','ks-sword-draw','压轴道具'),
             ('猛地摔下|轰然倒地','ks-dropstuff','压轴撞击')
             ] if i==len(project['scenes'])-1 and not effects else []
   else:
    rules = [('掉在地上|摔倒了|滑落在地','ks-dropstuff','掉落'),
             ('进来吧|推开门|打开门','game-se-0113','开门'),('翻开|拿出.*资料|递给.*表','game-se-0100','纸张'),
              ('茶.*请用|放下茶杯','ks-teacup','杯碟'),('来晚了|脚步声','game-se-0116','脚步'),
              ('电话响|铃声响','ks-phone','电话'),('先戴.*试试|先戴一天','game-se-0220','取戴道具'),
              ('拿起|递给|给你.*尝尝','ks-rustling','取物')]
   for pattern,sid,category in rules:
    match=re.search(pattern,zh)
    if match and sid in by_id and at-last_effect.get(sid,-1000)>25:
     # Footsteps lead speech; opening a door follows the invitation. Other
     # objects land on their phrase (caption-aligned when word times exist).
     voice=line.get('audioDuration',line['duration']-line.get('postGap',0))
     anchor=line
     if category=='脚步' and j:
      anchor=rows[j-1]['data']
      offset=max(0,anchor['duration']-.35)
     else:
      offset=voice if zh.endswith('进来吧。') else phrase_offset(line,match.start(),voice)
     effects.append({'url':by_id[sid]['url'],'lineId':anchor['id'],'offset':round(offset,3),
                     'volume':audio['seVolume'],'maxSeconds':1.2,'category':category,'reason':match[0]})
     last_effect[sid]=at;break
  for cue in scene.get('musicCues',[]):
   if blind and by_url.get(cue.get('url'),{}).get('onlyInHoldout'):raise ValueError('换曲指令指定了盲测排除曲')
  defaults(scene,{'musicCues':cues,'soundCues':effects})


def phrase_offset(line, index, seconds):
 cursor=0
 for cue in line.get('captionCues',[]):
  size=len(cue['text'])
  if cursor<=index<cursor+size:
   return min(seconds,cue['start']+(cue['end']-cue['start'])*(index-cursor)/size)
  cursor+=size
 return seconds*index/max(1,len(line['translation']))


def replan_narcissuu(project, sounds):
 for scene in project['scenes']:
  sources=scene.get('fieldSources',{})
  for key in ('bgm','bgmId','musicCues','soundCues'):
   if sources.get(key)=='preset:narcissuu':
    scene.pop(key,None)
    sources.pop(key,None)
 direct_narcissuu(project,sounds)


def plan(a):
 p=read_json(PROJECTS/f'{a.project}.json')
 if p.get('stylePreset')=='narcissuu':
  p['blind']=p.get('blind',False) or getattr(a,'blind',False)
  replan_narcissuu(p,read_json(LIBRARY/'sounds.json',[]))
  atomic_json(a.out,{'project':a.project,'stylePreset':'narcissuu','scenes':[{k:v for k,v in sc.items() if k in ('id','bgm','bgmId','musicCues','soundCues','musicMuted')} for sc in p['scenes']]})
  return
 tracks=pool();uses={};last={};sheet=[];branch=0
 def choose(mood,si,why,ensemble=False,hint=None):
  preferred=ENSEMBLE_PREFERRED[mood] if ensemble else []
  explicit=hint if hint in tracks else next((s['id'] for s in tracks.values() if hint and hint in (s.get('url'),s.get('name'))),None)
  def rank(s):
   return score(s,mood)+(30 if s['id']==explicit else 12-preferred.index(s['id']) if s['id'] in preferred else 2 if ensemble and s['id'].startswith(('game-bgm-','ks-','gal-')) else 0)
  ranked=sorted(tracks.values(),key=lambda s:-rank(s))
  for s in ranked:
   if rank(s)<=0:break
   if s['id']!=explicit and (uses.get(s['id'],0)>=MAX_USES or si-last.get(s['id'],-99)<WINDOW):continue
   uses[s['id']]=uses.get(s['id'],0)+1;last[s['id']]=si
   return {'soundId':s['id'],'name':s['name'],'work':s.get('work',s.get('sourceWork','')),'mood':mood,'tags':tags_of(s)[:6],'why':why,'needsDownload':not s.get('url')}
  raise SystemExit(f'no track left for {mood} at scene {si}')
 for si,sc in enumerate(p['scenes']):
  if sc.get('parallelBranch'):
   op=OPENING[branch%len(OPENING)];branch+=1
   entry={'index':si,'name':sc['name'],'bgm':choose(op,si,'开场：误会刚起，轻松怪文书基调'),'cues':[]}
   for ci,cue in enumerate(sc.get('musicCues') or []):
    mood='relief' if re.search('释然|拌嘴|澄清',cue.get('reason') or '') else 'sad'
    entry['cues'].append({'lineId':cue['lineId'],'offset':cue.get('offset',0),**choose(mood,si,'情绪转折：切ない而不沉重' if mood=='sad' else '误会解开：温柔释然')})
  else:
   mood=scene_mood(sc)
   inherited=bool(sc.get('continuation') and sheet)
   selected=None if sc.get('musicMuted') else sheet[-1]['bgm'] if inherited else choose(mood,si,'群像剧情段落选曲',True,sc.get('bgmHint'))
   entry={'index':si,'name':sc['name'],'bgm':selected,'inherit':inherited,'cues':[]}
   for cue in sc.get('musicCues') or []:
    if cue.get('musicMuted') or cue.get('url')=='':continue
    entry['cues'].append({'lineId':cue.get('lineId'),'offset':cue.get('offset',0),**choose(scene_mood({**sc,'bgmHint':cue.get('reason','')}),si,'剧情转曲',True,cue.get('soundId') or (cue.get('url') if cue.get('reason')=='台本指定 BGM' else None))})
  sheet.append(entry)
 atomic_json(a.out,{'project':a.project,'plan':sheet,'uses':uses})
 for e in sheet:
  print(e['index'],e['name'][:16],'|',(e['bgm'] or {}).get('mood','silent'),(e['bgm'] or {}).get('name','停乐'),*[f"| {c['mood']} {c['name']}" for c in e['cues']])
 print('TRACKS',len(uses),'max uses',max(uses.values(),default=0),'downloads needed',len({x['soundId'] for e in sheet for x in [e['bgm'],*e['cues']] if x and x['needsDownload']}))


def materialize(a):
 """Download chosen OpenTracks tracks (official form post, one per track) and write a gws director sheet."""
 import sound_cache
 plan_=read_json(a.out);p=read_json(PROJECTS/f"{plan_['project']}.json");urls={}
 if plan_.get('stylePreset')=='narcissuu':
  base=read_json(a.sheet_base)
  for sc in base['scenes']:
   row=plan_['scenes'][sc['index']]
   sc.update({k:v for k,v in row.items() if k in ('bgm','musicCues','soundCues')})
  atomic_json(a.sheet_out,base)
  return
 for sid in sorted({x['soundId'] for e in plan_['plan'] for x in [e['bgm'],*e['cues']] if x}):
  s=next((x for x in read_json(LIBRARY/'sounds.json',[]) if x['id']==sid),None)
  for attempt in range(4):
   if s and s.get('url'):break
   try:s=sound_cache.ensure(sid);print('DOWNLOADED',sid,s.get('seconds'),flush=True)
   except Exception as e:print('RETRY',sid,str(e)[:100],flush=True);import time;time.sleep(10)
  if not (s and s.get('url')):raise SystemExit('download failed '+sid)
  urls[sid]=s['url']
 base=read_json(a.sheet_base)
 by={sc['index']:sc for sc in base['scenes']}
 for e in plan_['plan']:
  sc=by.get(e['index'])
  if not sc:continue
  if e['bgm'] and not e.get('inherit'):
   sc['bgm']=urls[e['bgm']['soundId']]
   sc['bgmToast']={'title':e['bgm']['name'],'work':e['bgm'].get('work','')}
  for c in e['cues']:
   target_cue=next((old for old in sc.get('musicCues') or [] if old.get('lineId')==c.get('lineId') and old.get('offset',0)==c.get('offset',0) and old.get('url')!='' and not old.get('musicMuted')),None)
   if target_cue is not None:
    target_cue.update(url=urls[c['soundId']],soundId=c['soundId'],reason=c['why'])
    target=next((l for l in sc.get('lines',[]) if l['id']==c['lineId']),None)
    if target is not None:target['bgmToast']={'title':c['name'],'work':c.get('work',''),'offset':c.get('offset',0)}
  sc['musicReason']='按情绪分段选曲（bgm_plan.py）：'+' → '.join(([e['bgm']['mood']] if e['bgm'] else ['停乐'])+[c['mood'] for c in e['cues']])
 atomic_json(a.sheet_out,base);print('SHEET',a.sheet_out)


if __name__=='__main__':
 sys.path.insert(0,'.')
 ap=argparse.ArgumentParser();sp=ap.add_subparsers(dest='cmd',required=True)
 s=sp.add_parser('plan');s.add_argument('--project',required=True);s.add_argument('--blind',action='store_true');s.add_argument('--out',default='work/director/bgm-plan.json');s.set_defaults(f=plan)
 s=sp.add_parser('materialize');s.add_argument('--out',default='work/director/bgm-plan.json');s.add_argument('--sheet-base',required=True);s.add_argument('--sheet-out',required=True);s.set_defaults(f=materialize)
 a=ap.parse_args();a.f(a)
