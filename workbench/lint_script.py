"""Script linter: checks a bilingual script (.md) against text-library/rules/script-spec.md
before any voice is generated. Errors block production; warnings are for the writer.

  python -B lint_script.py inputs/<name>/bilingual.md [--json report.json]
Exit code 1 when there are errors.
"""
import argparse,json,re,sys
from pathlib import Path
from character_dictionary import check_script_dictionary
from director import parse_bilingual,sentences,phases

PHRASE_MAX=30          # characters between two punctuation marks (one breath, ~15 mora)
SENTENCE_MAX=60        # characters in one sentence (one 3-6 s subtitle page)
PHASE_SENTENCES=(1,9)  # sentences per phase of a branch
BAD_SYMBOLS='♡♥☆★♪♫※→←'

def letters(t):return len(re.sub(r'\W','',t))

def check_ja(who,ja,where,issues,style_preset=None):
 add=lambda sev,code,msg:issues.append({'severity':sev,'code':code,'where':where,'speaker':who,'message':msg})
 if re.search(r'\.{2,}|・{2,}|。。',ja):add('error','ascii-ellipsis','省略号写成「……」（两个全角…），不要用 ... 或 ・・・')
 if re.search(r'(?<!…)…(?!…)',ja):add('warn','single-ellipsis','单个「…」请写成「……」')
 if re.search('[%s]'%BAD_SYMBOLS,ja):add('warn','symbol','日语台本里不要用 %s 等符号：语音会读错或跳过'%BAD_SYMBOLS)
 cleaned_digits=re.sub(r'283(?=プロダクション|プロ|事務所|学園|の|っ)|4月1日','',ja)
 if re.search(r'[0-9０-９]',cleaned_digits):add('warn','digits','数字请写成汉字或假名（四月一日→しがつついたち 由读音词典处理），避免读错')
 if re.search(r'[A-Za-z]{2,}',ja):add('warn','latin','拉丁字母会被逐字母读，请改写成片假名')
 for s in sentences(ja):
  if style_preset=='narcissuu' and re.fullmatch(r'(?:……)+',ja.strip()):continue
  core=re.sub(r'[…—―、。！？!?「」『』\s]','',s)
  if not core:add('error','pause-only-sentence',f'「{s}」只有停顿没有台词：把停顿并到前后句，或删掉')
  elif re.fullmatch(r'[うぅあぁえぇおぉんっッー]+',core) and len(core)>6:add('warn','long-nonverbal',f'「{s}」长串拟声会被模型唱成哼声，压到6字以内')
  if letters(s)>SENTENCE_MAX:add('warn','long-sentence',f'句子 {letters(s)} 字：参考片一句≈3–5秒，建议拆成两句（>{SENTENCE_MAX}）')
  for p in re.split(r'[、，,。！？!?…—―]+',s):
   if letters(p)>PHRASE_MAX:add('warn','long-breath',f'「{p[:20]}…」{letters(p)} 字没有标点：参考片一口气≈15 mora，加「、」或「……」给换气点')
  if not re.search(r'[。！？!?…」』）)]$',s.strip()):add('warn','no-terminal',f'「{s[-12:]}」句末缺标点（。！？……）：句末标点决定停顿长度')
 if re.search(r'[（(][^）)]*[）)]',ja):add('info','stage-direction','括号里的舞台提示不会被念出来（已自动去掉），表情动作请写在「立绘状态」')
 for item in check_script_dictionary(who,ja):
  # 配角只做通用文字检查，不套用偶像的人设称呼约束。
  if who in ('believer','nurse','anchor') and item['code']!='simplified-kanji':continue
  add(item['severity'],item['code'],item['message'])

def lint(text,style_preset=None):
 from narcissuu_preset import header
 style_preset=style_preset or header(text,'stylePreset')
 issues=[]
 from director_ensemble import is_ensemble,parse_bilingual as parse_ensemble
 if is_ensemble(text):
  try:parsed=parse_ensemble(text)
  except (ValueError,TypeError) as e:return [{'severity':'error','code':'parse','where':'file','speaker':'','message':str(e)}],None
  for scene in parsed['scenes']:
   for i,r in enumerate(scene['records']):
    where=f"{scene['name']}#{i+1}"
    check_ja(r['speaker'],r['ja'],where,issues,style_preset)
    ratio=(letters(r['zh'])+4)/(letters(r['ja'])+4)
    if not .35<ratio<1.4:issues.append({'severity':'warn','code':'translation-length','where':where,'speaker':r['speaker'],'message':f'中日长度比 {ratio:.2f} 异常：中文字幕可能漏译或多译'})
  return issues,parsed
 try:parsed=parse_bilingual(text)
 except ValueError as e:return [{'severity':'error','code':'parse','where':'file','speaker':'','message':m} for m in str(e).splitlines()],None
 for kind in ('prologue','epilogue'):
  for i,r in enumerate(parsed[kind]):check_ja(r['speaker'],r['ja'],f'{kind}#{i+1}',issues,style_preset)
 for b in parsed['branches']:
  where=f"{b['number']:02d}.{b['sourceName']}"
  ja,zh=phases(b['ja']),phases(b['zh'])
  if len(ja)!=len(zh):issues.append({'severity':'error','code':'phase-mismatch','where':where,'speaker':b['speaker'],'message':f'日语 {len(ja)} 段、中文 {len(zh)} 段：两边都用 `[…]` 分段，段数必须一致'})
  if not b['direction']:issues.append({'severity':'warn','code':'no-direction','where':where,'speaker':b['speaker'],'message':'缺少 *（立绘状态：…）*'})
  for i,(a,c) in enumerate(zip(ja,zh)):
   check_ja(b['speaker'],a,f'{where} 段{i+1}',issues,style_preset)
   n=len(sentences(a))
   if not PHASE_SENTENCES[0]<=n<=PHASE_SENTENCES[1]:issues.append({'severity':'warn','code':'phase-length','where':f'{where} 段{i+1}','speaker':b['speaker'],'message':f'这一段 {n} 句：参考片一段 2–8 句'})
   r=(letters(c)+4)/(letters(a)+4)
   if not .35<r<1.4:issues.append({'severity':'warn','code':'translation-length','where':f'{where} 段{i+1}','speaker':b['speaker'],'message':f'中日长度比 {r:.2f} 异常：中文字幕可能漏译或多译'})
 return issues,parsed

def main():
 a=argparse.ArgumentParser();a.add_argument('script');a.add_argument('--json');a.add_argument('--style-preset',choices=['narcissuu']);a=a.parse_args()
 issues,parsed=lint(Path(a.script).read_text('utf-8'),a.style_preset)
 counts={s:sum(i['severity']==s for i in issues) for s in ('error','warn','info')}
 for i in issues:
  if i['severity']!='info':print(f"[{i['severity']}] {i['where']} {i['code']}: {i['message']}")
 summary={'script':a.script,'counts':counts,'branches':len(parsed['branches']) if parsed else 0}
 print(json.dumps(summary,ensure_ascii=False))
 if a.json:Path(a.json).write_text(json.dumps({'summary':summary,'issues':issues},ensure_ascii=False,indent=1),'utf-8')
 sys.exit(1 if counts['error'] else 0)

if __name__=='__main__':main()
