"""Character manner and dramatic context, separate from literal synthesis text."""
import re

MANNER={
 'mano':'柔らかく素直で穏やかな声。', 'hiori':'まじめで芯のある、明瞭な話し方。',
 'meguru':'人なつこく率直で、感情が伝わる声。','kogane':'親しみやすく情の深い声。台詞の方言を自然につなぐ。',
 'mamimi':'力の抜けた気だるい、落ち着いた口調。','sakuya':'品があり落ち着いた、包容力のある話し方。',
 'yuika':'親しみやすく少し照れを含む口調。','kiriko':'静かで柔らかい声。言葉を自然につなぐ。',
 'kaho':'若々しく素直で、はっきりした声。','chiyoko':'親しみやすく柔らかい、等身大の話し方。',
 'juri':'率直で少しぶっきらぼうな、芯のある口調。','rinze':'静かで丁寧な声。文全体を滑らかにつなぐ。',
 'natsuha':'自信があり端正で、はっきりした口調。','amana':'素直で親しみやすい、距離の近い話し方。',
 'tenka':'内気でためらいがちな、柔らかい声。','chiyuki':'落ち着いた大人の、優しく包むような声。',
 'asahi':'率直で好奇心のある、軽やかな話し方。','fuyuko':'言葉に芯があり、親しい相手には素の気持ちがにじむ声。',
 'mei':'人あたりがよく親しみやすい、素直な声。','toru':'自然体で淡々とした、余白のある口調。',
 'madoka':'落ち着いた率直な、感情を抑えた話し方。','koito':'ためらいがちな、まじめで一生懸命な声。',
 'hinana':'柔らかくのびやかで、自然体の話し方。','nichika':'背伸びがにじむ、率直で繊細な声。',
 'mikoto':'静かで簡潔な、落ち着いた話し方。','luca':'低めで率直な、感情に芯のある口調。',
 'hana':'柔らかく穏やかで、自然な距離感の声。','haruki':'控えめで丁寧な、繊細な話し方。',
 'hazuki':'落ち着いて気配りのある、大人の明瞭な声。',
 'producer':'若い成人男性。温和で自然な、明瞭な話し方。','president':'落ち着いた中年男性。包容力と重みのある、明瞭な話し方。',
}

def apply_delivery(project):
 for scene in project['scenes']:
  branch=bool(scene.get('parallelBranch'));revealed=False
  source_phases=[int(l.get('sourcePhase',l.get('phase',0))) for l in scene['lines'] if l.get('text')]
  final_source_phase=max(source_phases,default=0)
  if branch:scene['sourcePhaseCount']=len(set(source_phases))
  reveal_index=None
  if branch and final_source_phase>0:
   last_section=[(i,l) for i,l in enumerate(scene['lines']) if int(l.get('sourcePhase',l.get('phase',0)))==final_source_phase]
   explanation=re.compile(r'台本|小道具|エイプリルフール.{0,18}(?:冗談|勘違い|誤解)|誤解.{0,25}説明|嫌いになったわけじゃない|辞めるんじゃない')
   reveal_index=next((i for i,l in last_section if explanation.search(l.get('text',''))),last_section[0][0] if last_section else None)
   scene['revealLineIndex']=reveal_index
  for line_index,line in enumerate(scene['lines']):
   if line.get('lockedAudio') or not line.get('text'):continue
   line['voiceManner']=MANNER.get(line.get('voiceCharacter') or line['speaker'],'自然で明瞭な話し方。')
   if not branch:continue
   source_phase=int(line.get('sourcePhase',line.get('phase',0)));line.setdefault('sourcePhase',source_phase);text=line['text']
   # The provided script has both two-part and three-part routes. Its final
   # marked section is the reveal; the integer "2" is not universal.
   after_reveal=reveal_index is not None and line_index>=reveal_index
   phase=2 if after_reveal else source_phase
   line['phase']=phase
   if line.get('voiceStyleManual'):continue
   if after_reveal:
    first=not revealed;revealed=True
    line['deliveryContext']='误会已经解除，确认对方不会离开；揭晓后的羞恼、依恋与释然。'
    if first:style='surprised';reason='揭晓的第一反应，短促惊讶，随后留反应停顿'
    elif re.search('よかった|安心|力が抜け',text):style='relaxed';reason='确认不会离开，释然并放松'
    elif re.search('やった|嬉しい|うれしい|しあわせ',text):style='happy';reason='误会解除后的明亮喜悦，保留余下的泪意与兴奋'
    else:style='embarrassed';reason='误会解除后的羞恼与依恋，保留角色性格，避免全句持续惊叫'
   elif phase==1:
    line['deliveryContext']='误会尚未解除，强撑逐渐失效；担心失去相处的未来。'
    if line['speaker'] in ('juri','fuyuko','luca','madoka','nichika') and re.search('誰が泣|ムカつ|触ん',text):style='angry';reason='揭晓前仍在强撑和否认，保留愤怒掩饰脆弱的反应'
    elif re.search('行かない|行かん|お願い|ひとり|一人にしない|ダメ|無理|置いて',text):style='crying';reason='挽留到达情绪重点，克制的切实感，重点词放慢'
    elif re.search('泣いて.*ません|泣いて.*ない|泣く.*ない',text):style='worried';reason='强装镇定的否认，压着情绪说清台词'
    else:style='sad';reason='情绪逐渐溢出，保持清晰语句与自然停顿'
   else:
    line['deliveryContext']='误会尚未解除；试探与强装镇定，情绪尚未达到高潮。';style='worried';reason='疑虑与试探，给情绪升级保留空间'
    if re.search('うわ[あぁー]+[んン]|うぅ|涙.*止まら|悲しい|行かないで|行かんで|置いていかないで',text):phase=1;style='crying';reason='原稿在揭晓前已经明确失控或挽留，不把两段式台本的前半段全部当成平静铺垫'
    elif line['speaker'] in ('juri','fuyuko','luca','madoka','nichika') and re.search('ふざけ|バカヤロウ|出て行け|ムカつ|逃げ',text) and re.search('[！!]',text):style='angry';reason='揭晓前以强硬掩饰动摇，保留角色的愤怒与声线'
   line['phase']=phase
   line['voiceStyle']=style;line['directionReason']=reason
   line['emotion']={'worried':'thinking','sad':'sad','crying':'sad','surprised':'surprised','relaxed':'happy','embarrassed':'shy','happy':'happy','angry':'angry'}[style]
 return project
