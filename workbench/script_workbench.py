"""极简轻标记台本 (.kbs.txt) 剧作节奏体检、283 考据门禁、LoRA 覆盖检查与一键导入导演台工具。

用法：
  python -B script_workbench.py check <script.kbs.txt> [--json]
  python -B script_workbench.py import <script.kbs.txt> --id <prod-id> [--engine irodori] [--preset narcissuu]
  python -B script_workbench.py template --group illumination|alstroemeria|straylight|shhis|mixed -o <out.kbs.txt>
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import statistics
import sys

STUDIO = Path(__file__).resolve().parent
if str(STUDIO) not in sys.path:
    sys.path.insert(0, str(STUDIO))

from core import LIBRARY, ROOT  # noqa: E402
from kbs import api as kbs_api  # noqa: E402
from kbs.lore import storyboard as lore_sb  # noqa: E402
from kbs.sb import markup, model  # noqa: E402
from lint_script import check_ja as lint_check_ja, letters as lint_letters  # noqa: E402


LORA_ROOT = LIBRARY / 'irodori-lora'
PUNCT_RE = re.compile(r'[\s。、，,．.！!？?…—\-~～「」『』（）()【】《》"\'・]')


def load_anchors() -> dict:
    p = STUDIO / 'kbs' / 'lore' / 'data' / 'anti_ai_voice_anchors.json'
    if p.is_file():
        try:
            return json.loads(p.read_text('utf-8'))
        except Exception:
            pass
    return {'ai_cliche_patterns': {'zh': [], 'ja': []}, 'characters': {}}


def load_lora_inventory() -> dict[str, list[str]]:
    """读取本机已解压的 Irodori LoRA 角色与细粒度情绪 Voice ID 清单。"""
    inv: dict[str, list[str]] = {}
    reg = LORA_ROOT / 'registry.json'
    if reg.is_file():
        try:
            data = json.loads(reg.read_text('utf-8'))
            for cid, info in (data.get('characters') or {}).items():
                voices = info.get('voices') or []
                if isinstance(voices, dict):
                    inv[cid] = sorted(voices.keys())
                else:
                    inv[cid] = sorted(str(v) for v in voices)
            if inv:
                return inv
        except Exception:
            pass
    chars_dir = LORA_ROOT / 'characters'
    if chars_dir.is_dir():
        for cdir in sorted(chars_dir.iterdir()):
            if not cdir.is_dir():
                continue
            vfile = cdir / 'voices.json'
            lora_file = cdir / 'lora' / 'adapter_model.safetensors'
            if lora_file.is_file() and vfile.is_file():
                try:
                    inv[cdir.name] = sorted(json.loads(vfile.read_text('utf-8')).keys())
                except Exception:
                    inv[cdir.name] = []
    return inv


def strip_punct(text: str) -> str:
    return PUNCT_RE.sub('', text or '')


def analyze_script(path: Path) -> dict:
    raw = path.read_text('utf-8-sig')
    preview_id = re.sub(r'[^A-Za-z0-9_-]+', '-', path.stem).strip('-') or 'zz-check'
    sb = markup.parse(raw, identity=model.safe_id(preview_id))
    scenes = sb.get('scenes') or []
    beats = []
    for sc in scenes:
        for b in sc.get('beats') or []:
            beats.append((sc, b))

    # 1. 台本规范 lint 检查
    lint_errors = []
    lint_warnings = []
    style_preset = (sb.get('style') or {}).get('preset')
    for idx, (sc, b) in enumerate(beats, 1):
        speaker = b.get('speaker', '')
        ja = (b.get('sub') or {}).get('ja', '')
        zh = (b.get('sub') or {}).get('zh', '')
        loc = f"{sc['id']}/{b['id']} (#{idx} {speaker})"
        line_issues: list[dict] = []
        lint_check_ja(speaker, ja, loc, line_issues, style_preset=style_preset)
        if ja.strip() not in ('……', '…', '……！', '……？'):
            ratio = (lint_letters(zh) + 4) / (lint_letters(ja) + 4)
            if not 0.35 < ratio < 1.4:
                line_issues.append({
                    'severity': 'warn', 'code': 'translation-length', 'where': loc,
                    'speaker': speaker, 'message': f'中日长度比 {ratio:.2f} 异常：中文字幕可能漏译或多译',
                })
        for item in line_issues:
            sev = str(item.get('severity', 'warn')).lower()
            rec = {'loc': item.get('where', loc), 'code': item.get('code', 'lint'),
                   'message': item.get('message', ''), 'ja': ja[:40]}
            if sev == 'error':
                lint_errors.append(rec)
            elif sev == 'warn':
                lint_warnings.append(rec)

    # 2. 283 官设考据门禁
    lore_issues = []
    try:
        for sc in scenes:
            for sev, msg in lore_sb.issues(sc, {}, human=False):
                lore_issues.append({'level': sev, 'loc': sc['id'], 'message': msg})
            for b in sc.get('beats') or []:
                for sev, msg in lore_sb.issues(sc, {}, beat=b, human=False):
                    lore_issues.append({'level': sev, 'loc': f"{sc['id']}/{b['id']}", 'message': msg})
    except Exception as exc:
        lore_issues.append({'level': 'warn', 'code': 'lore-skip', 'message': f'考据检查跳过: {exc}'})

    # 3. Narcissuu 剧作节奏体检
    total = len(beats)
    narrator_beats = [b for _, b in beats if b.get('speaker') == 'narrator']
    monologue_beats = [b for _, b in beats if (b.get('voice') or {}).get('monologue')]
    silence_beats = [b for _, b in beats if (b.get('sub') or {}).get('ja', '').strip() in ('……', '…')]
    zh_lens = [len(strip_punct((b.get('sub') or {}).get('zh', ''))) for _, b in beats
               if (b.get('sub') or {}).get('ja', '').strip() not in ('……', '…')]
    ja_lens = [len(strip_punct((b.get('sub') or {}).get('ja', ''))) for _, b in beats
               if (b.get('sub') or {}).get('ja', '').strip() not in ('……', '…')]
    ellipsis_cnt = sum(1 for _, b in beats if '……' in ((b.get('sub') or {}).get('ja', '') + (b.get('sub') or {}).get('zh', '')))

    # 单句交替比例（连说=1 的发言回合占比）
    runs = []
    for _, b in beats:
        sp = b.get('speaker')
        if runs and runs[-1][0] == sp:
            runs[-1][1] += 1
        else:
            runs.append([sp, 1])
    single_turn_ratio = (sum(1 for _, c in runs if c == 1) / len(runs)) if runs else 0.0

    # 找“AI 长墙句”（中文去标点 > 24 字 或 日文 > 42 字）
    long_walls = []
    for idx, (sc, b) in enumerate(beats, 1):
        zh_c = len(strip_punct((b.get('sub') or {}).get('zh', '')))
        ja_c = len(strip_punct((b.get('sub') or {}).get('ja', '')))
        if zh_c > 24 or ja_c > 42:
            long_walls.append({
                'index': idx, 'scene': sc['id'], 'speaker': b.get('speaker'),
                'zhChars': zh_c, 'jaChars': ja_c,
                'zh': (b.get('sub') or {}).get('zh', '')[:48],
            })

    # 3b. AI 腔/OOC 坏味扫描 + 四拍节奏波动 + 场间衔接检查
    anchors_data = load_anchors()
    cliche_zh = [re.compile(pat) for pat in (anchors_data.get('ai_cliche_patterns', {}).get('zh') or [])]
    cliche_ja = [re.compile(pat) for pat in (anchors_data.get('ai_cliche_patterns', {}).get('ja') or [])]
    ai_cliches = []
    for idx, (sc, b) in enumerate(beats, 1):
        ja = (b.get('sub') or {}).get('ja', '')
        zh = (b.get('sub') or {}).get('zh', '')
        for pat in cliche_zh:
            if pat.search(zh):
                ai_cliches.append({'index': idx, 'scene': sc['id'], 'speaker': b.get('speaker'),
                                   'lang': 'zh', 'match': pat.pattern, 'text': zh[:42]})
        for pat in cliche_ja:
            if pat.search(ja):
                ai_cliches.append({'index': idx, 'scene': sc['id'], 'speaker': b.get('speaker'),
                                   'lang': 'ja', 'match': pat.pattern, 'text': ja[:42]})

    short_punch_ratio = (sum(1 for n in zh_lens if n <= 9) / len(zh_lens)) if zh_lens else 0.0
    zh_stdev = round(statistics.pstdev(zh_lens), 1) if len(zh_lens) >= 2 else 0.0
    scene_transition_warnings = []
    for si, sc in enumerate(scenes):
        sbeats = sc.get('beats') or []
        if not sbeats:
            continue
        if sbeats[0].get('speaker') == 'narrator':
            scene_transition_warnings.append(f"{sc['id']}({sc.get('title','')}) 首句使用了上帝旁白，建议改用人物动作/物件直接切入")
        if si > 0:
            prev_cast = {b.get('speaker') for b in (scenes[si - 1].get('beats') or [])}
            cur_cast = {b.get('speaker') for b in sbeats[:3]}
            if not (prev_cast & cur_cast) and not (sc.get('set') or {}).get('card'):
                scene_transition_warnings.append(f"{scenes[si-1]['id']}→{sc['id']} 人物完全切换且未设时间/地点卡，易造成衔接断层")

    speaker_counts = Counter(b.get('speaker') for _, b in beats)
    median_zh = round(statistics.median(zh_lens), 1) if zh_lens else 0.0
    median_ja = round(statistics.median(ja_lens), 1) if ja_lens else 0.0

    rhythm_notes = []
    if narrator_beats:
        rhythm_notes.append(f'发现 {len(narrator_beats)} 句上帝视角旁白（Narcissuu 剧情篇正片推荐 0 旁白，改用角色推门/物件动作演出来）')
    if median_zh > 17:
        rhythm_notes.append(f'中文去标点中位句长 {median_zh} 字偏长（标杆 8–15 字），建议把解释性长句拆成碎句交锋')
    if total >= 10 and single_turn_ratio < 0.50:
        rhythm_notes.append(f'单句轮换率 {single_turn_ratio*100:.1f}% 偏低（标杆 55%–83%），角色连说过多容易像念稿')
    if total >= 10 and short_punch_ratio < 0.20:
        rhythm_notes.append(f'短拍爆发句（≤9中文字）仅 {short_punch_ratio*100:.1f}%（建议 ≥25%），缺少抢话/愣住/反问的节奏起伏')
    if total >= 15 and ellipsis_cnt / total < 0.30:
        rhythm_notes.append(f'省略号呼吸占比 {ellipsis_cnt/total*100:.1f}% 偏低（标杆 50%–67%），可适当加入迟疑气口或沉默停顿')
    if long_walls:
        rhythm_notes.append(f'存在 {len(long_walls)} 句“AI 长墙句”（中文>24字或日文>42字），建议拆句')
    if ai_cliches:
        rhythm_notes.append(f'检出 {len(ai_cliches)} 处疑似 AI 翻译腔/模板傲娇套话，建议逐句改写为活人口语')
    rhythm_notes.extend(scene_transition_warnings)

    # 4. 本机全量声线覆盖度（11 人 LoRA + 20 人多参考干声 + 12 路人/职员内置导词）
    lora_inv = load_lora_inventory()
    voices_json_path = STUDIO / 'library' / 'voices' / 'voices.json'
    multiref_inv = json.loads(voices_json_path.read_text('utf-8')) if voices_json_path.is_file() else {}
    npc_builtin = {
        'mob_male', 'mob_female', 'staff_male', 'staff_female', 'reporter',
        'fan_male', 'fan_female', 'shopkeeper', 'narrator', 'anchor', 'nurse', 'believer',
    }
    cast_coverage = {}
    for sp, cnt in speaker_counts.most_common():
        if sp in lora_inv:
            cast_coverage[sp] = {'lines': cnt, 'lora': True, 'tier': 'lora', 'voicesCount': len(lora_inv[sp]), 'sampleVoices': lora_inv[sp][:6]}
        elif sp in multiref_inv:
            n_refs = len((multiref_inv[sp] or {}).get('ref_wavs') or [])
            cast_coverage[sp] = {'lines': cnt, 'lora': False, 'tier': 'multiref', 'fallback': f'local-multiref({n_refs}refs)'}
        elif sp in npc_builtin:
            cast_coverage[sp] = {'lines': cnt, 'lora': False, 'tier': 'npc-caption', 'fallback': 'local-npc-caption'}
        else:
            cast_coverage[sp] = {'lines': cnt, 'lora': False, 'tier': 'unknown', 'fallback': 'unmapped'}

    return {
        'file': str(path),
        'title': sb.get('title'),
        'preset': (sb.get('style') or {}).get('preset'),
        'voiceEngine': sb.get('voiceEngine'),
        'scenesCount': len(scenes),
        'beatsCount': total,
        'lintErrors': lint_errors,
        'lintWarnings': lint_warnings,
        'loreIssues': lore_issues,
        'rhythm': {
            'narratorLines': len(narrator_beats),
            'monologueLines': len(monologue_beats),
            'monologueRatio': round(len(monologue_beats) / total, 3) if total else 0.0,
            'silenceLines': len(silence_beats),
            'medianZhChars': median_zh,
            'medianJaChars': median_ja,
            'zhStdev': zh_stdev,
            'shortPunchRatio': round(short_punch_ratio, 3),
            'singleTurnRatio': round(single_turn_ratio, 3),
            'ellipsisRatio': round(ellipsis_cnt / total, 3) if total else 0.0,
            'longWalls': long_walls[:10],
            'aiCliches': ai_cliches[:12],
            'transitionWarnings': scene_transition_warnings,
            'notes': rhythm_notes,
        },
        'loraCoverage': cast_coverage,
    }


def print_report(rep: dict) -> None:
    print(f"=== 轻标记台本体检：{rep['title']} ===")
    print(f"场景: {rep['scenesCount']} 场 | 台词: {rep['beatsCount']} 句 | 预设: {rep['preset']} | 引擎: {rep['voiceEngine']}")
    r = rep['rhythm']
    print(f"\n[1] 剧作节奏诊断 (对标 Narcissuu 剧情篇)")
    print(f"  - 上帝旁白  : {r['narratorLines']} 句 (推荐 0)")
    print(f"  - 中位句长  : 中文 {r['medianZhChars']} 字 (目标 8-15) / 日文 {r['medianJaChars']} 字 (目标 14-24)")
    print(f"  - 单句轮换率: {r['singleTurnRatio']*100:.1f}% (目标 ≥55%) | 短拍爆发(≤9字): {r.get('shortPunchRatio',0)*100:.1f}% (建议 ≥25%) | 句长波动σ={r.get('zhStdev',0)}")
    print(f"  - 省略号呼吸: {r['ellipsisRatio']*100:.1f}% | 独白: {r['monologueLines']} 句 ({r['monologueRatio']*100:.1f}%) | 沉默行: {r['silenceLines']} 句")
    for note in r['notes']:
        print(f"  ! {note}")
    if r.get('aiCliches'):
        print("  疑似 AI 套话/OOC 坏味:")
        for c in r['aiCliches'][:6]:
            print(f"    #{c['index']} [{c['speaker']}/{c['lang']}] 命中「{c['match']}」: {c['text']}")
    if r['longWalls']:
        print("  过长句示例:")
        for w in r['longWalls'][:5]:
            print(f"    #{w['index']} [{w['speaker']}] 中{w['zhChars']}字/日{w['jaChars']}字: {w['zh']}")

    print(f"\n[2] 规范与 283 考据门禁")
    print(f"  - Lint 错误: {len(rep['lintErrors'])} | 警告: {len(rep['lintWarnings'])}")
    for e in rep['lintErrors'][:10]:
        print(f"    [ERR] {e['loc']} ({e['code']}): {e['message']}")
    lore_errs = [x for x in rep['loreIssues'] if x.get('level') == 'error']
    print(f"  - 考据错误 : {len(lore_errs)} | 提示: {len(rep['loreIssues']) - len(lore_errs)}")
    for item in rep['loreIssues'][:8]:
        print(f"    [{item.get('level','info').upper()}] {item.get('message') or item}")

    print(f"\n[3] 本地 Irodori LoRA 声线覆盖")
    for sp, info in rep['loraCoverage'].items():
        if info['lora']:
            print(f"  ✓ {sp:12s} ({info['lines']:3d} 句) -> 已装 LoRA ({info['voicesCount']} 种细粒度情绪音色)")
        else:
            print(f"  · {sp:12s} ({info['lines']:3d} 句) -> 无 LoRA（回退 {info['fallback']}）")


TEMPLATES = {
    'illumination': """# 放课后的雨伞借条（illumination STARS 短剧示范）
@预设 cinema-pure
@配音 irodori
@模式 semi

// 【架构卡片】
// 导火索：事务所玄关多出一把男款深蓝折叠伞，伞柄贴着一张字迹娟秀的借条「昨晚谢谢，下次一起吃咖喱」。
// 爆点机制：[1] 性格盲区离谱推理（灯织按线索做时间表排除法） + [2] 跨频双关（P 以为在聊新曲合宿行程） + [3] 温馨日常零帧切战斗服（真乃的平静补刀）。
// 铁律：零上帝视角旁白；中位句长 8–15 中文字；单句快打。

== 第一幕 · 玄关的深蓝折叠伞 | 背景=事务所 | 转场=fade
// [爆点:性格盲区] 零开场白，直接撞见物件开局
めぐる（惊）：あっ！灯織、真乃！傘立てに知らない傘があるよ！ || 啊！灯织、真乃！伞架里有把不认识的伞！
灯織（认真）：……男物の折り畳み傘？プロデューサーのものではありませんね。 || ……男款折叠伞？不是制作人的。
真乃（困惑）：ほわっ……持ち手に、付箋が貼ってありますよ？ || 呼哇……伞柄上，好像贴着便签哦？
めぐる（兴奋）：どれどれ……『昨夜はありがとう、今度カレー食べに行こうね』だって！ || 我看看……写着“昨晚谢谢，下次一起去吃咖喱吧”！
灯織（紧张）：……ちょっと待ってください。昨夜、プロデューサーは終電まで事務所に残っていたはずです。 || ……等一下。昨晚制作人应该一直留在事务所直到末班车才对。
真乃（温柔）：あ、でも……「ありがとう」って、なんだか優しい字ですね。 || 啊，不过……“谢谢”这两个字，写得好温柔呢。
灯織（傲娇）：真乃、感心している場合じゃありません！ || 真乃，现在不是感叹字迹的时候！
めぐる（惊）：えっ、つまりこれって……プロデューサー、昨日だれかと相合傘したってこと！？ || 咦，这么说难道……制作人昨晚跟谁共撑一把伞了！？
真乃（笑）：ふふっ、もしそうなら、しっかりお話を聞かないといけませんね……？ || 呵呵，如果真是那样的话，可得好好听他解释清楚呢……？
灯織（紧张·独白）：……今の真乃、笑顔なのに一番怖いです。 || ……刚才的真乃，明明在笑却最可怕。

== 第二幕 · 跨频审讯现场 | 背景=事务所 | 转场=slide
// [爆点:跨频双关 + 无意识直球]
@音效 ks-dooropen
プロデューサー：お疲れ、みんな揃ってるな。どうかしたか？ || 辛苦了，大家都在啊。怎么了？
灯織（认真）：プロデューサー。昨夜の予定について、確認したいことがあります。 || 制作人。关于昨晚的行程，我有件事想确认。
プロデューサー：ん？ああ、昨夜のか。急な雨でずぶ濡れになってな、助かったよ。 || 嗯？啊，昨晚啊。突然下大雨淋透了，真是帮大忙了。
めぐる（惊）：ほらー！やっぱり誰かと会ってたんでしょ！ || 看吧！果然跟谁见面了吧！
プロデューサー：そりゃまあ。帰り道でばったり会って、そのまま傘を借りたんだ。 || 那当然。回家的路上正好碰见，就顺便借了把伞。
灯織（傲娇）：そ、そのままって……相手は女性ですよね！？ || 顺、顺便什么的……对方是女性对吧！？
プロデューサー：……え？いや、隣のビルのカレー屋のマスターだが……。 || ……啊？不是，是隔壁大楼咖喱店的老板大叔啊……。
めぐる（惊）：えっ！？おじさん！？ || 咦！？是大叔！？
プロデューサー：達筆だろ？娘さんに代筆させたって笑ってたぞ。 || 字很漂亮吧？他还笑着说是让女儿代写的呢。
真乃（羞）：ほわぁ……よかったぁ。じゃあ、今度みんなで行きましょうね、プロデューサーさん。 || 呼哇……太好了。那下次大家一起去吃吧，制作人先生。
灯織（羞·看别处）：……べ、別に、変な心配をしていたわけではありませんから。 || ……才、才不是在胡思乱想什么奇怪的事呢。
""",
    'alstroemeria': """# 甜花的限定布丁失踪事件（ALSTROEMERIA 短剧示范）
@预设 cinema-pure
@配音 irodori
@模式 semi

// 【架构卡片】
// 导火索：休息室冰箱里贴着「留给制作人先生」的限定焦糖布丁不翼而飞，只剩一把带草莓酱的小勺。
// 爆点机制：[1] 明牌看破与温柔拱火（千雪） + [2] 自我退让崩溃（甘奈） + [3] 观察力意外补刀（甜花）。

== 第一幕 · 空荡荡的冰箱 | 背景=事务所 | 转场=fade
甘奈（惊）：えっ！？冷蔵庫の限定プリン、なくなってるんだけど！？ || 咦！？冰箱里的限定布丁怎么不见了！？
甜花（困惑）：あうぅ……なーちゃん、そこにスプーンだけ残ってるよ……？ || 啊呜……小奈，那里只剩下一把勺子了哦……？
千雪（温柔）：ふふっ、あらあら。プロデューサーさんのお名前、書いてあったのにね〜。 || 呵呵，哎呀呀。明明上面还写着制作人先生的名字呢~。
甘奈（紧张）：まさか、他の誰かがプロデューサーさんに食べさせちゃったとか……！ || 难道说，是别的什么人已经喂制作人先生吃掉了吗……！
甜花（羞）：て、甜花じゃないよ……甜花はさっきイチゴのジャムしか食べてないもん……。 || 不、不是甜花哦……甜花刚才只吃了草莓酱而已……。
千雪（笑）：……ねえ甜花ちゃん。そのスプーンの先に、赤いのがついてない？ || ……呐甜花酱。那把勺子尖上，是不是沾着红红的东西呀？
""",
    'straylight': """# 后台忘关的麦克风（Straylight 短剧示范）
@预设 cinema-pure
@配音 irodori
@模式 semi

// 【架构卡片】
// 导火索：排练室监听音箱忘关，冬优子在休息间切换到本音抱怨 P 熬夜不吃饭，全被外面听见。
// 爆点机制：0.1 秒营业切本音（冬优子） + 朝日直球揭底 + 爱依精准补刀。

== 第一幕 · 零点一秒声线切换 | 背景=事务所 | 转场=fade
冬優子（营业·笑）：プロデューサーさんっ、差し入れありがとうございますっ！ふゆ、感激しちゃいました〜！ || 制作人先生，谢谢您的慰问品！冬优感动得不行啦~！
朝日（兴奋）：おおっ！プリンっすね！冬優子ちゃん、さっそく食べていいっすか！？ || 哦哦！是布丁的说！冬优子酱，可以马上吃吗！？
愛依（笑）：あはは、プロデューサーも相変わらず気が利くじゃん！ || 啊哈哈，制作人还是一如既往地贴心嘛！
冬優子（本音·怒）：……ったく。あの人、自分はコンビニのおにぎり一個で済ませたくせに。 || ……真是的。那家伙自己明明只啃了个便利店饭团。
愛依（惊）：おっと、冬優子ちゃん、マイクのランプ赤く光ってるよ！？ || 哦豁，冬优子酱，麦克风的指示灯还亮着红灯哦！？
冬優子（本音·羞）：っ！？なっ……今の全部、聞こえてたわけじゃないでしょうね！？ || 唔！？什……刚才那些不会全被听见了吧！？
""",
    'shhis': """# 深夜练习室的便当盒（SHHis 短剧示范）
@预设 cinema-pure
@配音 irodori
@模式 semi

== 第一幕 · 谁留下的夜宵 | 背景=事务所 | 转场=fade
にちか（怒）：はぁ！？なんで美琴さんのレッスンバッグの横に、お姉ちゃんの筑前煮があるんですか！？ || 哈！？为什么美琴小姐的训练包旁边，会有姐姐做的筑前煮啊！？
美琴（平静）：……さっき、プロデューサーが置いていった。私の分と、にちかの分。 || ……刚才制作人放这儿的。有我的份，也有日花的份。
にちか（羞）：えっ……あたしの分まで！？べ、別に頼んでないんですけど！？ || 咦……连我的份也有！？才、才没有求他带呢！？
""",
    'mixed': """# 283 跨组联动起手模板（已装 LoRA 角色优先）
@预设 cinema-pure
@配音 irodori
@模式 semi

== 第一幕 · 导火索 | 背景=事务所 | 转场=fade
真乃（困惑）：ほわっ……プロデューサーさん、テーブルに誰かの忘れ物がありますよ？ || 呼哇……制作人先生，桌上有谁落下的东西哦？
千雪（温柔）：ふふっ、どれどれ……あら、これって冬優子ちゃんのメモかしら〜？ || 呵呵，我看看……哎呀，这难道是冬优子酱的便签吗~？
冬優子（本音·惊）：っ！？ち、千雪さん、それは見ちゃダメですってば！！ || 唔！？千、千雪小姐，那个绝对不能看啦！！
""",
}


def cmd_check(args: argparse.Namespace) -> int:
    path = Path(args.file).resolve()
    rep = analyze_script(path)
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print_report(rep)
    lore_errs = [x for x in rep['loreIssues'] if x.get('level') == 'error']
    return 1 if (rep['lintErrors'] or lore_errs) else 0


def cmd_import(args: argparse.Namespace) -> int:
    path = Path(args.file).resolve()
    rep = analyze_script(path)
    if not args.force and rep['lintErrors']:
        print_report(rep)
        print(f"\n[阻断] 存在 {len(rep['lintErrors'])} 条 lint 错误，请修复后再导入（或加 --force 强制导入）。")
        return 2
    raw = path.read_text('utf-8-sig')
    sb = markup.parse(raw, identity=model.safe_id(args.id))
    if getattr(args, 'voiceless', None):
        from voiceless import add_speakers
        add_speakers(sb, args.voiceless)
    if args.engine:
        sb['voiceEngine'] = args.engine
    style = sb.setdefault('style', {})
    style['preset'] = args.preset or style.get('preset') or 'cinema-pure'
    dumped = markup.dump(sb)
    res = kbs_api.import_production(args.id, 'markup', text=dumped, root=ROOT)
    prod_id = res['id'] if isinstance(res, dict) and 'id' in res else args.id
    print(f"[OK] 已导入并编译作品: {prod_id}")
    print(f"  - 分镜源: studio/productions/{prod_id}/storyboard.json")
    print(f"  - 编译工程: studio/projects/{prod_id}.json")
    print(f"  - 导演台预览: http://127.0.0.1:7863/director.html?id={prod_id}")
    print(f"  - 审片台链接: http://127.0.0.1:7863/review.html?project={prod_id}")
    return 0


def cmd_template(args: argparse.Namespace) -> int:
    content = TEMPLATES[args.group]
    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(content, encoding='utf-8')
        print(f"[OK] 已写入模板: {out}")
    else:
        print(content)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='283 怪文书轻标记台本体检与一键导入工具')
    sub = parser.add_subparsers(dest='cmd', required=True)

    p_chk = sub.add_parser('check', help='对 .kbs.txt 轻标记台本跑节奏/考据/lint/LoRA覆盖体检')
    p_chk.add_argument('file', help='轻标记台本路径')
    p_chk.add_argument('--json', action='store_true', help='以 JSON 格式输出')
    p_chk.set_defaults(func=cmd_check)

    p_imp = sub.add_parser('import', help='一键导入 .kbs.txt 到 v11 导演台并编译')
    p_imp.add_argument('file', help='轻标记台本路径')
    p_imp.add_argument('--id', required=True, help='新作品 ID（如 zz-mano-umbrella-v1）')
    p_imp.add_argument('--engine', choices=['irodori', 'fish', 'edge'], default='irodori')
    p_imp.add_argument('--preset', choices=['cinema-pure', 'adv-283', 'ensemble-28'],
                       help='覆盖台本预设，未指定时沿用台本或默认 cinema-pure')
    p_imp.add_argument('--force', action='store_true', help='忽略 lint 错误强制导入')
    p_imp.add_argument('--voiceless', action='extend', nargs='+', help='仅字幕与提示音的角色 ID（可多个）')
    p_imp.set_defaults(func=cmd_import)

    p_tpl = sub.add_parser('template', help='生成适配本地 LoRA 阵容的极简轻标记模板')
    p_tpl.add_argument('--group', choices=sorted(TEMPLATES.keys()), default='illumination')
    p_tpl.add_argument('-o', '--output', help='输出文件路径（省略则打印到终端）')
    p_tpl.set_defaults(func=cmd_template)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == '__main__':
    raise SystemExit(main())
