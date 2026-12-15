"""Scene-specific direction grounded in the local original-performance archive.

Parameters are editorial production decisions, not canon facts or measured TTS
speed multipliers. This policy is opt-in per line and never alters older films.
"""
import copy,hashlib,json,re
from functools import lru_cache
from pathlib import Path
from core import LIBRARY,read_json,asset_path,run

POLICY='character-memory-v7';VERSION='memory-delivery-1.0'
READINGS={'ご決意':'ごけつい','拝読':'はいどく','名残惜しく':'なごりおしく','お仕え':'おつかえ','小道具':'こどうぐ','始末書':'しまつしょ','専任':'せんにん','退任':'たいにん','貴方':'あなた','Pたん':'ぴーたん','隅に置けない':'すみにおけない'}
# Articulation baseline | comma gap | ellipsis gap | sentence gap | phrase limit
# Quieter speech need not have slower syllables: Mikoto/Natsuha retain clarity.
PARAMS={
 'mano':(.97,.26,.60,.55,42),'hiori':(.99,.25,.62,.52,43),'meguru':(1.02,.22,.48,.47,44),
 'kogane':(.99,.24,.57,.51,44),'mamimi':(.85,.36,.72,.62,35),'sakuya':(1.01,.26,.60,.55,44),
 'yuika':(.99,.24,.57,.51,42),'kiriko':(.96,.44,.88,.67,28),'kaho':(1.01,.23,.52,.53,39),
 'chiyoko':(1.01,.23,.50,.48,43),'juri':(.99,.25,.60,.51,42),'rinze':(.77,.75,1.18,.92,27),
 'natsuha':(1.04,.23,.56,.49,44),'amana':(.95,.27,.58,.53,40),'tenka':(.91,.46,.84,.72,27),
 'chiyuki':(.99,.31,.65,.59,42),'asahi':(1.03,.23,.53,.50,42),'fuyuko':(.99,.26,.62,.55,42),
 'mei':(1.01,.25,.57,.51,43),'toru':(1.02,.35,.68,.67,35),'madoka':(1.01,.32,.69,.63,43),
 'koito':(.90,.38,.75,.62,33),'hinana':(.96,.33,.67,.61,40),'nichika':(.88,.29,.66,.57,38),
 'mikoto':(1.04,.30,.65,.57,43),'luca':(.99,.34,.73,.62,39),'hana':(.99,.30,.61,.56,41),
 'haruki':(.90,.38,.77,.65,34),'hazuki':(.88,.31,.61,.57,43),
 'producer':(.98,.26,.55,.53,45),'president':(1.02,.29,.60,.59,45),
}
MANNER={
 'mano':'穏やかで素直。小さくためらってから気持ちを伝える。',
 'hiori':'まじめで律儀。取り繕った説明と、言いかけて止まる本音を分ける。',
 'meguru':'人なつこく率直。明るさが揺らぐ瞬間は一度立ち止まる。',
 'kogane':'親しみ深い長崎方言。ばい、けん、よかの言い回しを保つ。',
 'mamimi':'気だるく低めの自然な声。言葉を急がずゆっくり発音し、ですー等の語尾を少し伸ばす。間に本心をにじませる。',
 'sakuya':'落ち着いた王子様らしい語り。相手を包む余裕が揺らぐ瞬間を静かに表す。',
 'yuika':'気安く機転の利く口調。冗談めかす声から、言葉を選ぶ本音へ移る。',
 'kiriko':'静かで柔らかな丁寧語。短い意味のまとまりごとに間を取り、急いでつながない。',
 'kaho':'素直で若々しい明瞭な声。大切な言葉だけを強め、説明を急がない。',
 'chiyoko':'親しみやすい等身大の声。慌てた問いかけと真剣な言葉を区別する。',
 'juri':'率直で少しぶっきらぼう。強い言い方の奥の動揺を残し、ずっと叫ばない。',
 'rinze':'静かで古風な丁寧語。一語一語をゆっくり大切に発音する。凛世、プロデューサーさまを大切に、意味のまとまりの間を十分取る。',
 'natsuha':'自信があり端正で明瞭。きびきびした説明から、言いづらい本音の前で一度ためらう。',
 'amana':'親しみやすく明るい口語。不安を隠す笑顔と、本当に安心した声を区別する。',
 'tenka':'内気で小さな声。言い出す前にためらい、言葉のまとまりごとに間を置く。',
 'chiyuki':'大人の柔らかく落ち着いた丁寧語。相手への気遣いの奥の切実さを残す。',
 'asahi':'率直で好奇心の強い口調。っすを自然に。疑問を尋ね、初めての感情には一瞬考え込む。',
 'fuyuko':'信頼する相手への私的な口調。可愛い営業声にせず、強がる言葉の奥の動揺を表す。',
 'mei':'日常の親しいギャル口調。うち、っしょ、じゃんを自然に。舞台用の別口調にしない。',
 'toru':'自然体で短く率直。言い終わってから余白を置き、説明を足しすぎない。',
 'madoka':'冷静で皮肉を含む丁寧語。言葉は明瞭に、返す前の沈黙で距離を表す。',
 'koito':'まじめで一生懸命。小さく言いよどみ、確かめる言葉の前に息を整える。',
 'hinana':'自分の気持ちをはっきり持つ柔らかな口調。長い語尾を自然に伸ばす。',
 'nichika':'背伸びした丁寧語。強がりと不安を区別し、怒った言葉を早口で畳みかけすぎない。',
 'mikoto':'静かで簡潔。発音は自然に明瞭で、答える前に一度考える。',
 'luca':'低めでぶっきらぼう。防御的な強い言葉と、その後の弱い短い言葉を分ける。',
 'hana':'自然に親しい柔らかな口語。台詞にある方言を保ち、意図的なささやきにはしない。',
 'haruki':'感性豊かな柔らかい丁寧語。思いを探す間と、ひらめいた時の温かさを表す。',
 'hazuki':'気配りのある大人の丁寧語。仕事の説明は明瞭に、驚く前には一度言葉を止める。',
 'producer':'温和な成人男性。相手の言葉を受け止め、説明と返答を落ち着いて分ける。',
 'president':'落ち着いた成人男性。仕事の話は端正に、困った反応には短い間を取る。',
}

@lru_cache(maxsize=64)
def memory(identity):return read_json(LIBRARY/'character-memory'/identity/'memory.json',{})

def style_for(line,text):
 """Scene state wins over isolated positive/negative keywords."""
 who=line.get('voiceCharacter') or line['speaker'];phase=int(line.get('phase',0));base=line.get('voiceStyle','calm')
 if line.get('voiceStyleManual'):return base,'manual'
 if not line.get('memoryDelivery',{}).get('parallelBranch'):
  if who=='hazuki':
   if re.match(r'^[…\s]*おはよう',text):return 'happy','office-greeting'
   if re.search('えええ|早く|本気にし|説明してきて',text):return 'nervous','office-alarm'
   if re.search('辞任届|退任|[！!][？?]|[？?][！!]',text):return 'surprised','office-discovery'
  if who=='producer' and re.search('まずい|えっ|ええ|勘弁|埋まって|残業',text):return 'worried','office-bewildered'
  if who=='president':return 'confident','office-deadpan'
  return base,'non-branch'
 if phase==2:
  if '揭晓的第一反应' in line.get('directionReason','') and line.get('text','').lstrip().startswith(text.lstrip()):return 'surprised','reveal'
  if re.search(r'台本|小道具|エイプリルフール|誤解|勘違い',text) and re.search('[？?！!]',text):return 'surprised','reveal'
  if re.search(r'よかった|安心|力が抜け|どこにも行かないんだ|どこにも行かないのね',text):return 'relaxed','relief'
  if who in ('mamimi','madoka','fuyuko','juri','nichika','luca'):
   return ('angry','relief-behind-reproach') if re.search('バカ|ばか|クズ|ふざけ|ペテン|ウソつき|許|命は|噛み|責任',text) else ('embarrassed','guarded-affection')
  if re.search(r'やった|うれしい|嬉しい|しあわせ',text):return 'happy','joy-after-relief'
  if who in ('toru','mikoto','rinze','kiriko','haruki','chiyuki'):return 'relaxed','quiet-relief'
  return 'embarrassed','affection-after-relief'
 if phase==1:
  if who in ('mamimi','madoka','fuyuko','juri','nichika','luca') and re.search('泣いて.*(?:ない|ません)|誰が|ムカつ|触|見るな|ずるい|っつ',text):return 'worried','defensive-vulnerability'
  if who in ('kiriko','rinze','toru','mikoto','mamimi','haruki','chiyuki'):return 'sad','contained-pain'
  if re.search('行かない|行かん|一人に|ひとりに|置いて|お願い|見捨て|無理|無理たい',text):return 'crying','pleading'
  return 'sad','vulnerability'
 if who in ('mamimi','yuika','madoka'):
  return 'sarcastic','covering-insecurity'
 if who in ('juri','fuyuko','luca','nichika') and re.search('ふざけ|逃げ|出て行|許|ウソ|バカ|ねえか|何だと',text):return 'angry','defensive'
 if who in ('meguru','kogane','mei','amana') and re.search('あはは|大丈夫|冗談|安心|笑顔|ウソ|っしょ',text):return 'worried','forced-composure'
 if who in ('toru','mikoto'):return 'worried','quiet-question'
 return 'worried','uncertainty'

def phrase_units(line,clean):
 from performance_plugin import speech_units
 identity=line.get('voiceCharacter') or line['speaker'];limit=PARAMS[identity][4]
 if line.get('speechPhrasing')=='phrase-v10':
  # Reference rhythm (33 Narcissuu videos, 2026-11-11): utterances of ~15 mora (~3.3 s)
  # with ~0.9 s breaths between. Split at every sentence end; inside a long sentence
  # split at an ellipsis or comma once the phrase is long. Never split a word.
  out=[];pending=''
  size=lambda t:len(re.sub(r'\W','',t))
  for atom in speech_units(clean):
   if pending:
    terminal=bool(re.search(r'[。！？!?][」』]*$',pending))
    soft=bool(re.search(r'(?:…+|、|，|,)[」』]*$',pending))
    if (terminal and size(pending)>=4) or (soft and size(pending)>=14) or (re.search(r'…+[っッ]?[」』]*$',pending) and size(pending)>=6 and size(atom)>=4) or size(pending+atom)>30:out.append(pending);pending=''
   pending+=atom
  if pending:
   if out and size(pending)<4:out[-1]+=pending
   else:out.append(pending)
  return out
 if line.get('speechPhrasing')=='contextual-v9':
  # One request per line where it fits, so pitch and energy do not reset at
  # every sentence end. Split only for length, or where the line genuinely
  # turns into a surprised reaction (the reveal beat), never on regex style
  # flips between neighbouring sentences.
  limit=58;out=[];pending=''
  for atom in speech_units(clean):
   size=len(re.sub(r'\W','',pending));terminal=bool(re.search(r'[。！？!?][」』]*$',pending))
   turn=bool(pending and size>=6 and terminal and 'surprised' in (style_for(line,pending)[0],style_for(line,atom)[0]) and style_for(line,pending)[0]!=style_for(line,atom)[0])
   if pending and size>=9 and (len(re.sub(r'\W','',pending+atom))>limit or turn):out.append(pending);pending=''
   pending+=atom
  if pending:
   if out and len(re.sub(r'\W','',pending))<10 and len(re.sub(r'\W','',out[-1]+pending))<=limit+12:out[-1]+=pending
   else:out.append(pending)
  return out
 if line.get('speechPhrasing')=='contextual-v8':
  # Give the model a coherent clause, rather than resetting at every hesitation.
  # Subtitle pages are planned separately and never dictate synthesis requests.
  limit=42 if identity in ('rinze','kiriko','tenka') else 58
  out=[];pending=''
  for atom in speech_units(clean):
   tiny=len(re.sub(r'\W','',pending))<9
   terminal=bool(re.search(r'[。！？!?][」』]*$',pending))
   different=bool(pending and len(re.sub(r'\W','',pending))>=12 and style_for(line,pending)[0]!=style_for(line,atom)[0])
   if pending and not tiny and (len(pending+atom)>limit or terminal or different):out.append(pending);pending=''
   pending+=atom
  if pending:
   if out and len(re.sub(r'\W','',pending))<5 and len(out[-1]+pending)<=limit+12:out[-1]+=pending
   else:out.append(pending)
  return out
 if line.get('speechContextRepair') and len(clean)<=65 and not re.search('よかった|安心|やった|ありがとう',clean):return [clean]
 # Punctuation is the only split boundary. Never split a word to match captions.
 atoms=speech_units(clean);out=[];pending=''
 for atom in atoms:
  if re.fullmatch(r'(?:コホン|こほん|ゴホン|コ、コホン|こ、こほん)[。！？!…\s]*',atom):
   if pending:out.append(pending);pending=''
   out.append(atom);continue
  tiny=len(re.sub(r'\W','',pending))<5
  boundary=bool(re.search(r'[。！？!?][」』]*$',pending))
  hesitation=identity in ('rinze','kiriko','tenka','koito','haruki') and bool(re.search('[…、,]$',pending)) and len(re.sub(r'\W','',pending))>=6
  quoted_fragment=bool(re.match(r'^[…\s]*[「『]',pending) and re.search(r'[」』]。$',pending) and len(pending)<24)
  dangling_topic=bool(re.search(r'のこと[、,，…]+$',pending))
  if pending and not tiny and not quoted_fragment and not dangling_topic and (boundary or hesitation or len(pending+atom)>limit):out.append(pending);pending=''
  pending+=atom
 if pending:
  if out and len(re.sub(r'\W','',pending))<4 and len(out[-1]+pending)<=limit+10:out[-1]+=pending
  else:out.append(pending)
 return out

def delivery_control(line,text):
 who=line.get('voiceCharacter') or line['speaker'];base,comma,ellipse,sentence,_=PARAMS[who];style,intent=style_for(line,text)
 if line.get('speechPhrasing') in ('contextual-v8','contextual-v9') and int(line.get('phase',0))<2 and not line.get('voiceStyleManual'):
  if who=='fuyuko' and re.search('約束|ウソつき',line.get('text','')) and line.get('face')=='face_cry':style,intent='sad','contained-pain'
  elif who=='asahi' and re.search('苦しく|目の奥|苦しい',text):style,intent='sad','contained-pain'
 if style in ('sad','crying'):
  rate=base*(.97 if who in ('rinze','tenka','kiriko') else .94)
 elif style in ('worried','embarrassed'):rate=base*.98
 elif style=='happy':rate=base*1.02
 else:rate=base
 if intent in ('forced-composure','covering-insecurity'):rate=base
 if line.get('speechRate') is not None:rate=float(line['speechRate'])
 tail=text.rstrip('」』”’ ')
 if re.search('[…—―]',tail[-4:]):gap=ellipse
 elif tail.endswith(('、',',','，')):gap=comma
 else:gap=sentence
 if line.get('speechPhrasing')=='phrase-v10':
  # Breaths between phrases as the reference takes them (median 0.88 s, p90 2.2 s),
  # shaped by how the phrase ends; and ~10% slower inside the phrase (4.6 vs 5.75 mora/s).
  gap=.78 if tail.endswith(('？','?')) else .62 if tail.endswith(('！','!')) else 1.0 if re.search('[…—―]',tail[-4:]) else .45 if tail.endswith(('、',',','，')) else .82
  rate*=.9
 if style=='surprised':gap=max(gap,.66 if who not in ('rinze','tenka') else .95)
 if intent in ('contained-pain','pleading','defensive-vulnerability'):gap+=.12 if who!='rinze' else .18
 descriptions={
  'reveal':'予想外の意味を知り、短く問い返す。直前の悲しみは完全には消えていない。',
  'relief':'本当に安心して、張りつめた力がほどける。',
  'quiet-relief':'大げさに笑わず、ほっとした気持ちを静かに伝える。',
  'relief-behind-reproach':'安心した直後の照れ隠しの叱責。語気は強いが、憎しみや怒鳴り声にはしない。',
  'guarded-affection':'強い言い方を残しながら、離れてほしくない気持ちをにじませる。',
  'joy-after-relief':'安心してから喜びが明るく出る。',
  'affection-after-relief':'少し拗ねて照れながら、親しい相手に願いを伝える。',
  'defensive-vulnerability':'泣いていないと強がる。言葉は強めでも、途中で気持ちが揺らぐ。',
  'contained-pain':'声を張らず、悲しみを押さえながら、意味の切れ目で言葉を選ぶ。',
  'pleading':'引き止めたい切実な願い。核心の言葉を丁寧に強調し、台詞にない泣き声は足さない。',
  'vulnerability':'強がりがほどけ、悲しみが声ににじむ。',
  'covering-insecurity':'皮肉や軽口で不安を隠す。本当に楽しそうには笑わない。',
  'defensive':'強い言葉で相手を責めながら動揺を隠す。ずっと叫ばない。',
  'forced-composure':'平気なふりをして相手に確かめる。安心しきった声にはしない。',
  'quiet-question':'淡々と確かめるが、答えを待つ不安を残す。',
  'uncertainty':'ためらいながら相手の本心を確かめる。',
  'non-branch':'仕事の会話として自然に、文の切れ目で間を取る。',
  'office-greeting':'朝の挨拶は明るく親しみやすく、軽く微笑んで話す。',
  'office-alarm':'事情に気づいて慌てるが、大人の明瞭な発音を保つ。',
  'office-discovery':'書類の意外な内容に気づき、短く驚いて確かめる。',
  'office-bewildered':'事態に気づいて困惑する。間を取り、仕事の説明から素の反応へ切り替える。',
  'office-deadpan':'少し気まずさを隠して、平然と重みのある口調で説明する。最後に小さな可笑しみを残す。',
  'manual':'指定された場面の気持ちを自然に伝える。',
 }
 caption=MANNER[who]+descriptions[intent]+'台詞にない笑い声やため息を足さない。'
 if who in ('nichika','hazuki','koito','haruki') and rate<.93:caption+='早口にせず、言葉を一つずつ落ち着いて発音する。'
 if line.get('speechPhrasing') in ('contextual-v8','contextual-v9','phrase-v10'):
  caption+='同じ文の意味を保ち、文の途中で声の調子を不自然に立て直さずに話す。'
  if who=='fuyuko' and intent=='contained-pain':caption+='いつもの強気が途切れ、涙をこらえて最後は小さな声になる。'
  if who=='mamimi':caption+='気だるい語尾を残し、問いかけと本音を同じ呼吸でつなぐ。'
 emotion={'sad':'sad','crying':'sad','worried':'thinking','sarcastic':'thinking','angry':'angry','embarrassed':'shy','relaxed':'happy','happy':'happy','surprised':'surprised'}.get(style,line.get('emotion','calm'))
 stance={'pleading':'pleading','defensive':'defensive','defensive-vulnerability':'concern','contained-pain':'concern','vulnerability':'concern','covering-insecurity':'concern','uncertainty':'concern','forced-composure':'concern','reveal':'reveal','relief-behind-reproach':'affection','guarded-affection':'affection','quiet-relief':'soft','relief':'soft','affection-after-relief':'affection','joy-after-relief':'soft'}.get(intent,'neutral')
 return {'style':style,'intent':intent,'actingIntent':stance,'emotion':emotion,'rate':round(max(.7,min(1.2,rate)),3),'pauseAfter':round(gap,3),'deliveryCaption':caption}

def annotate_line(line,scene):
 who=line.get('voiceCharacter') or line['speaker'];doc=memory(who)
 if not doc:raise ValueError('Missing original character memory: '+who)
 digest=hashlib.sha256(json.dumps({'speechProfile':doc['speechProfile'],'pace':doc['pace']},ensure_ascii=False,sort_keys=True).encode()).hexdigest()[:20]
 line['memoryDelivery']={'version':VERSION,'character':who,'sourceDigest':digest,'memoryUrl':f'/media/library/character-memory/{who}/memory.json','parallelBranch':bool(scene.get('parallelBranch')),'mode':'private' if who=='fuyuko' else 'daily' if who=='mei' else 'scene-specific','originalPace':doc['pace']['summary'],'editorialParameters':dict(zip(['articulationBaseline','commaGap','ellipsisGap','sentenceGap','phraseLimit'],PARAMS[who]))}
 line['speechPolicy']=POLICY;line['voiceManner']=MANNER[who];line['performanceVersion']='performance-link-5.0'
 style,intent=style_for(line,line['text']);line.update(voiceStyle=style,deliveryEmotion={'sad':'sad','crying':'sad','worried':'thinking','sarcastic':'thinking','angry':'angry','embarrassed':'shy','relaxed':'happy','happy':'happy','surprised':'surprised'}.get(style,'calm'))
 line['memoryDelivery']['sceneIntent']=intent
 line['preGap']=float(line.get('preGap',0));line['postGap']=max(PARAMS[who][3],.8 if int(line.get('phase',0))==2 and re.search('台本|小道具|勘違い',line['text']) else 0)
 # Motion/eye rules are still secondary to manually chosen poses and directions.
 line['actingProfile']={'version':'character-acting-v7','headIntensity':.44 if who in ('rinze','kiriko','toru','mikoto','madoka') else .6 if who in ('mamimi','tenka','haruki','chiyuki') else .78,'gazeAwayShare':.68 if who in ('rinze','kiriko','tenka','koito','haruki') else .55 if who in ('mamimi','madoka','fuyuko','juri','luca') else .36,'blinkPeriod':5.3 if who in ('rinze','mamimi','toru','mikoto') else 4.2,'minHeadCueGap':9 if who in ('rinze','kiriko','mikoto','toru') else 7,'sceneIntent':intent}
 return line

def fixed_pack(who,seconds=25,limit=5):
 """One reference pack per character for every line (voice A/B winner 'D', 2026-11-11):
 best-owned original clips up to ~25 s, at most 5. Keeps timbre and pitch from moving
 between lines the way per-phase picks do."""
 doc=memory(who)
 samples=[s for s in doc['originalSamples'] if not s.get('duplicateOf') and not s.get('excludeFromPace') and s.get('contextScope') not in ('dream-or-stage-fiction','seasonal-prop-context','quoted-message-reading') and 1.4<=s['seconds']<=13]
 def score(s):
  m=s.get('measurements',{});rate=m.get('conversationMoraPerSecond') or 5
  return (3 if s.get('voiceOwnership',{}).get('matchingText') else 0)+(1 if 3<=s['seconds']<=9 else 0)-(2 if rate>10 else 0)
 out=[];total=0;folder=LIBRARY/'character-memory'/who/'tts-references';folder.mkdir(exist_ok=True)
 for s in sorted(samples,key=score,reverse=True):
  if total>=seconds or len(out)>=limit:break
  path=folder/(s['sampleId']+'.wav')
  if not path.exists():run(['ffmpeg','-y','-v','error','-i',str(asset_path(s['audio'])),'-ac','1','-ar','24000',str(path)],capture_output=True)
  out.append({'path':str(path),'sampleId':s['sampleId'],'sourceUrl':s.get('sourceUrl'),'sourceText':s.get('text')});total+=s['seconds']
 return out

def select_references(line):
 who=line.get('voiceCharacter') or line['speaker'];doc=memory(who)
 if who in ('producer','president'):return [] # Keep the user's already selected synthetic casting.
 if line.get('referencePolicy')=='fixed-pack':return fixed_pack(who)
 samples=[s for s in doc['originalSamples'] if not s.get('duplicateOf') and not s.get('excludeFromPace') and s.get('contextScope') not in ('dream-or-stage-fiction','seasonal-prop-context','quoted-message-reading') and 1.4<=s['seconds']<=13]
 if who=='fuyuko':
  private=[s for s in samples if re.search('っつー|ほんとの|あんた|のよ|わよ|けど',s['text']) and '♡' not in s['text']]
  if len(private)>=2:samples=private
 if who=='mei':samples=[s for s in samples if s.get('contextScope')!='cool-mode-context']
 desired='warm' if int(line.get('phase',0))==2 else 'vulnerable' if int(line.get('phase',0))==1 else 'ordinary'
 def score(s):
  ownership=s.get('voiceOwnership',{}).get('matchingText');m=s.get('measurements',{});rate=m.get('conversationMoraPerSecond') or 5
  return (3 if ownership else 0)+(2 if desired in s.get('candidateTags',s.get('tags',[])) else 0)+(1 if 3<=s['seconds']<=9 else 0)-(2 if rate>10 else 0)
 selected=sorted(samples,key=score,reverse=True)[:3]
 folder=LIBRARY/'character-memory'/who/'tts-references';folder.mkdir(exist_ok=True)
 refs=[]
 for s in selected:
  path=folder/(s['sampleId']+'.wav')
  if not path.exists():run(['ffmpeg','-y','-v','error','-i',str(asset_path(s['audio'])),'-ac','1','-ar','24000',str(path)],capture_output=True)
  refs.append({'path':str(path),'sampleId':s['sampleId'],'sourceUrl':s['sourceUrl'],'sourceText':s['text']})
 return refs
